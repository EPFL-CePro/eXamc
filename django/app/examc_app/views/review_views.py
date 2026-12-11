"""REVIEW MODULE VIEWS
This file contains all views used for the review module
"""

import json
import logging
import math
import os
import pathlib
import uuid
import zipfile
from functools import wraps
from typing import Any

from celery.result import AsyncResult
from django.conf import settings
from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.http import HttpResponse, HttpResponseBadRequest, JsonResponse
from django.http.request import HttpRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from examc_app.decorators import exam_permission_required
from examc_app.forms.review import (
    DeleteUnrecognizedReviewScansForm,
    GradingSchemeCheckboxFormSet,
    GradingSchemeForm,
)
from examc_app.models import (
    Exam,
    PageMarkers,
    PageMarkersUser,
    PagesGroup,
    PagesGroupComment,
    PagesGroupGradingSchemeCheckedBox,
    PagesGroupStudentReportNote,
    QuestionGradingScheme,
    QuestionGradingSchemeCheckBox,
    ReviewLock,
    Student,
    UnrecognizedReviewScan,
)
from examc_app.services.celery_tasks import ACTIVE_CELERY_STATES, is_celery_task_active
from examc_app.services.import_data.upload import get_upload_scan_pending_context
from examc_app.services.review.grading import (
    get_amc_question_layout_and_marks,
    get_review_corr_box_index,
    get_shown_grading_scheme,
    get_student_report_note,
)
from examc_app.services.review.locks import cleanup_expired_review_locks
from examc_app.services.review.unrecognized_scans import (
    build_unrecognized_review_scan_context,
)
from examc_app.signing import make_token_for, verify_and_get_path
from examc_app.tasks import import_exam_scans
from examc_app.utils.amc_db_queries.layout import AmcLayoutDbManager, get_amc_copy_nr
from examc_app.utils.amc_db_queries.scoring import AmcScoringDbManager
from examc_app.utils.amc_functions import (
    get_amc_marks_positions_data,
    get_amc_project_path,
)
from examc_app.utils.marker_rendering import (
    build_scan_path_for_copy_page,
    render_review_background,
)
from examc_app.utils.review_functions import (
    assign_unrecognized_review_scan_file,
    delete_unrecognized_review_scan_file,
    get_grading_scheme_checkboxes,
    get_question_points,
    get_scan_url,
    get_scans_list_by_copy,
    has_full_points,
)
from examc_app.utils.review_settings_guards import (
    decimal_value_changed,
    grading_scheme_has_usage,
)
from examc_app.utils.review_upload_state import (
    get_pending_amc_import_upload_task_id,
    set_pending_amc_import,
)
from examc_app.utils.view_context_helpers import ViewContext

logger = logging.getLogger(__name__)


def _get_unrecognized_review_block_response(request: HttpRequest, exam: Exam):
    unresolved_count = UnrecognizedReviewScan.objects.filter(
        exam=exam, resolved=False
    ).count()
    if not unresolved_count:
        return None

    pending_task_id = get_pending_amc_import_upload_task_id(request, exam.pk)
    if is_celery_task_active(pending_task_id):
        return None

    message = (
        f"Assign or delete all unrecognized scans before continuing review "
        f"({unresolved_count} remaining)."
    )
    if (
        request.headers.get("x-requested-with") == "XMLHttpRequest"
        or request.headers.get("HX-Request") == "true"
    ):
        return HttpResponse(message, status=409)

    messages.warning(request, message)

    return redirect(f"{reverse('import', kwargs={'exam_pk': exam.pk})}?tab=review")

def block_review_until_unrecognized_scans_assigned(view_func):
    @wraps(view_func)
    def _wrapped(request: HttpRequest, *args, **kwargs):
        exam = get_object_or_404(Exam, pk=kwargs.get("exam_pk"))
        response = _get_unrecognized_review_block_response(request, exam)
        if response:
            return response
        return view_func(request, *args, **kwargs)

    return _wrapped


class ReviewUnrecognizedScansBlockMixin:
    def dispatch(self, request: HttpRequest, *args, **kwargs):
        exam = get_object_or_404(Exam, pk=kwargs.get("exam_pk"))
        response = _get_unrecognized_review_block_response(request, exam)
        if response:
            return response
        return super().dispatch(request, *args, **kwargs)


@require_POST
@exam_permission_required(["manage"])
def upload_scans(request: HttpRequest, exam_pk: int) -> JsonResponse:
    """
    Receives a zip of scanned copies and starts importing it in the background.

    :param request: The HTTP request, with the zip in ``exams_zip_file`` and optionally ``delete_old_data=on``.
    :param exam_pk: The primary key of the exam.

    :return: 202 with ``message``, ``task_id``, ``status_url`` and ``cancel_url`` once the import has started,
        or an error status with ``error`` (409 when an import is already running).
    """
    exam = get_object_or_404(Exam, pk=exam_pk)

    view_context = ViewContext(exam=exam)

    if get_upload_scan_pending_context(request, exam.pk)["upload_task_active"]:
        return JsonResponse(
            {
                "error": "Scans are already being imported for this exam. Wait for that import, or cancel it."
            },
            status=409,
        )

    if not view_context.project_imported:
        return JsonResponse(
            {"error": "Import and compile the AMC project before uploading scans."},
            status=409,
        )

    zip_file = request.FILES.get("exams_zip_file")
    if zip_file is None:
        return JsonResponse({"error": "No zip file provided."}, status=400)
    if not zipfile.is_zipfile(zip_file):
        return JsonResponse(
            {"error": "This file isn't a valid .zip archive."}, status=400
        )

    delete_old_data = request.POST.get("delete_old_data") == "on"

    temp_file_path = os.path.join(settings.AUTOUPLOAD_ROOT, f"exam_{exam.pk}.zip")
    os.makedirs(os.path.dirname(temp_file_path), exist_ok=True)
    with open(temp_file_path, "wb") as temp_file:
        temp_file.writelines(zip_file.chunks())

    # The page sends the task id it will follow, so it can show the import's progress while this request
    # still runs (in eager mode, until the import is over). Anything that isn't an unused UUID is replaced.
    try:
        task_id = str(uuid.UUID(request.POST.get("task_id", "")))
    except ValueError:
        task_id = str(uuid.uuid4())
    if AsyncResult(task_id).state != "PENDING":  # already used by another task
        task_id = str(uuid.uuid4())

    set_pending_amc_import(request, exam.pk, upload_task_id=task_id)
    request.session.save()
    import_exam_scans.apply_async(
        args=(temp_file_path, exam.pk, delete_old_data), task_id=task_id
    )

    return JsonResponse(
        {
            "message": "Upload received. The scans are being imported.",
            "task_id": task_id,
            "status_url": reverse("upload_scans_status", kwargs={"exam_pk": exam.pk, "task_id": task_id}),
            "cancel_url": reverse("cancel_upload_scans", kwargs={"exam_pk": exam.pk, "task_id": task_id}),
        },
        status=202,
    )


@require_GET
@exam_permission_required(["manage"])
def upload_scans_status(
    request: HttpRequest, exam_pk: int, task_id: str
) -> JsonResponse:
    """
    Reports where a scans import task is: ``running``, ``done`` or ``failed``.

    :param request: The HTTP request.
    :param exam_pk: The primary key of the exam.
    :param task_id: The id returned by ``upload_scans``.

    :return: ``status``, plus ``cancel_url`` while it runs, ``progress`` (``current``, ``total``, ``description``)
        while the task reports it, and ``error`` and ``cancelled`` when it failed.
    """
    result = AsyncResult(task_id)
    if result.state == "SUCCESS":
        status = "done"
    elif result.state in ACTIVE_CELERY_STATES:
        status = "running"
    else:
        status = "failed"

    body: dict[str, Any] = {
        "status": status,
        "unrecognized_count": UnrecognizedReviewScan.objects.filter(
            exam_id=exam_pk, resolved=False
        ).count(),
    }

    if status == "running":
        body["cancel_url"] = reverse(
            "cancel_upload_scans", kwargs={"exam_pk": exam_pk, "task_id": task_id}
        )

    # Set by the task's celery_progress ProgressRecorder: current, total and description.
    info = result.info if isinstance(result.info, dict) else {}
    current, total = info.get("current"), info.get("total")
    if (
        status == "running"
        and isinstance(current, int)
        and isinstance(total, int)
        and total > 0
    ):
        body["progress"] = {
            "current": current,
            "total": total,
            "description": info.get("description") or "",
        }

    if status == "failed":
        if result.state == "REVOKED":
            body["cancelled"] = True
            body["error"] = "The scans import was cancelled."
        else:
            # The exception stays in the logs: it can contain paths and other server details.
            logger.error(
                "Scans import %s for exam %s failed: %r",
                task_id,
                exam_pk,
                result.result,
            )
            body["error"] = (
                "The scans couldn't be imported. Check the zip file and try again."
            )
    return JsonResponse(body)


@require_POST
@exam_permission_required(["manage"])
def cancel_upload_scans(
    request: HttpRequest, exam_pk: int, task_id: str
) -> JsonResponse:
    """
    Stops a scans import task.

    :return: ``message`` once stopped, or 409 with ``error`` when the task isn't running anymore.
    """
    if not is_celery_task_active(task_id):
        return JsonResponse(
            {"error": "This scans import isn't running anymore."}, status=409
        )

    # A waiting task won't start; a running one has its worker process stopped.
    AsyncResult(task_id).revoke(terminate=True)
    logger.info(
        "Scans import %s for exam %s cancelled by %s", task_id, exam_pk, request.user
    )

    return JsonResponse({"message": "The scans import was cancelled."})


@exam_permission_required(["manage"])
@require_GET
def unrecognized_review_scans_table(request: HttpRequest, exam_pk: int):
    exam = get_object_or_404(Exam, pk=exam_pk)

    view_context = ViewContext(exam=exam)
    view_context.update(
        unrecognized_review_scans=build_unrecognized_review_scan_context(exam)
    )
    return render(
        request,
        "import/_import_types/_unrecognized_review_scans_table.html",
        view_context.as_dict(),
    )


def _assign_unrecognized_scan(exam, user, scan_id: str, copy_no: str, page_no: str, assignment_mode: str) -> str:
    """
    Assigns an unrecognized scan of the exam to a copy and page, from the values of a row of the table.

    :return: The message for the user. Raises ValueError, with a message meant for the user, when it can't be assigned.
    """
    # Numbers: positive integers only, so nothing else reaches the query or the file paths built from them.
    numbers = {}
    for field, value, label in (("scan_id", scan_id, "scan"), ("copy_no", copy_no, "copy"), ("page_no", page_no, "page")):
        value = value.strip()
        if not value.isdecimal() or int(value) < 1:
            raise ValueError(f"The {label} number must be a whole number of 1 or more.")
        numbers[field] = int(value)

    # The modes offered in the table's select.
    if assignment_mode not in ("normal", "extra"):
        raise ValueError("The mode must be a normal page or an extra page.")

    unrecognized_scan = UnrecognizedReviewScan.objects.filter(
        pk=numbers["scan_id"], exam=exam, resolved=False
    ).first()
    if unrecognized_scan is None:
        raise ValueError("This scan doesn't exist or was already assigned or deleted.")

    try:
        assigned_scan = assign_unrecognized_review_scan_file(
            unrecognized_scan, numbers["copy_no"], numbers["page_no"], assignment_mode, resolved_by=user,
        )
    except ValueError as exc:
        raise ValueError(f"{unrecognized_scan.filename}: {exc}") from exc

    if assigned_scan.assigned_mode == UnrecognizedReviewScan.ASSIGNMENT_MODE_EXTRA:
        page_label = pathlib.Path(assigned_scan.assigned_relative_path).stem.rsplit("_", 1)[-1]
    else:
        page_label = assigned_scan.assigned_page_no
    return f"Assigned {assigned_scan.filename} to copy {assigned_scan.assigned_copy_no}, page {page_label}."


@require_POST
@exam_permission_required(["manage"])
def assign_unrecognized_review_scans(request: HttpRequest, exam_pk: int) -> JsonResponse:
    """
    Assigns one or more unrecognized scans, each to the copy and page of its row of the table. They're assigned in the
    order received (the table's: the first page of a new copy creates it before the next ones).

    :param request: The HTTP request, with ``scan_id``, ``copy_no``, ``page_no`` and ``assignment_mode`` once per
        scan, in the same order.
    :param exam_pk: The primary key of the exam.

    :return: ``message``, the number of scans ``assigned`` and the ``errors`` of the scans that couldn't be assigned,
        once at least one is assigned; otherwise an error status with ``error`` (and ``errors``). The page sends the
        selected rows in batches, as Django refuses requests with more than DATA_UPLOAD_MAX_NUMBER_FIELDS fields.
    """
    exam = get_object_or_404(Exam, pk=exam_pk)
    rows = [request.POST.getlist(field) for field in ("scan_id", "copy_no", "page_no", "assignment_mode")]
    if not rows[0] or len({len(values) for values in rows}) != 1:
        return JsonResponse({"error": "Select the scans to assign, then try again."}, status=400)

    assigned: list[str] = []
    errors: list[str] = []
    # Each scan is assigned on its own: a later failure doesn't undo the files already moved.
    for scan_id, copy_no, page_no, assignment_mode in zip(*rows):
        try:
            assigned.append(_assign_unrecognized_scan(exam, request.user, scan_id, copy_no, page_no, assignment_mode))
        except ValueError as exc:
            errors.append(str(exc))

    if not assigned:
        # A single scan: its error is the answer
        if len(errors) == 1:
            return JsonResponse({"error": errors[0]}, status=400)
        return JsonResponse({"error": "No scan could be assigned.", "errors": errors}, status=400)
    message = assigned[0] if len(assigned) == 1 else f"Assigned {len(assigned)} scans."
    return JsonResponse({"message": message, "assigned": len(assigned), "errors": errors})


@exam_permission_required(["manage"])
@require_POST
def delete_unrecognized_review_scan(request: HttpRequest, exam_pk: int) -> JsonResponse:
    """
    Deletes one unrecognized scan.

    :param request: The HTTP request, with ``scan_id``.
    :param exam_pk: The primary key of the exam.

    :return: ``message`` once deleted, or an error status with ``error``.
    """
    exam = get_object_or_404(Exam, pk=exam_pk)

    # A positive integer only, so nothing else reaches the query.
    scan_id = request.POST.get("scan_id", "").strip()
    if not scan_id.isdecimal() or int(scan_id) < 1:
        return JsonResponse({"error": "The scan number must be a whole number of 1 or more."}, status=400)

    unrecognized_scan = UnrecognizedReviewScan.objects.filter(
        pk=int(scan_id), exam=exam, resolved=False
    ).first()
    if unrecognized_scan is None:
        return JsonResponse({"error": "This scan doesn't exist or was already assigned or deleted."}, status=404)

    try:
        deleted_scan = delete_unrecognized_review_scan_file(unrecognized_scan, resolved_by=request.user)
    except ValueError as exc:
        # Raised for scans that can't be deleted, with a message meant for the user.
        return JsonResponse({"error": str(exc)}, status=400)
    except OSError:
        logger.exception("Unable to delete unrecognized review scan pk=%s", unrecognized_scan.pk)
        return JsonResponse({"error": "Unable to delete this scan file. Please try again."}, status=500)

    return JsonResponse({"message": f"Deleted {deleted_scan.filename}."})


@exam_permission_required(["manage"])
@require_POST
def delete_unrecognized_review_scans(request: HttpRequest, exam_pk: int) -> JsonResponse:
    """
    Deletes the selected unrecognized scans.

    :param request: The HTTP request, with the selected scans' ids in ``scan_ids``.
    :param exam_pk: The primary key of the exam.

    :return: ``message`` and the ``errors`` of the scans that couldn't be deleted, once at least one is deleted;
        otherwise an error status with ``error`` (and ``errors``).
    """
    exam = get_object_or_404(Exam, pk=exam_pk)
    form = DeleteUnrecognizedReviewScansForm(request.POST, exam=exam)
    if not form.is_valid():
        return JsonResponse({"error": "Select valid unresolved scans for this exam, then try again."}, status=400)

    deleted_count = 0
    errors: list[str] = []
    # Each file has its own transaction: a later failure must not undo the audit
    # records for files that have already been removed from disk.
    for scan in form.cleaned_data["scan_ids"]:
        try:
            delete_unrecognized_review_scan_file(scan, resolved_by=request.user)
        except (ValueError, UnrecognizedReviewScan.DoesNotExist):
            errors.append(f"Could not delete {scan.filename}. Refresh the list and try again.")
        except OSError:
            logger.exception("Unable to delete unrecognized review scan pk=%s", scan.pk)
            errors.append(f"Unable to delete {scan.filename}. Please try again.")
        else:
            deleted_count += 1

    if not deleted_count:
        return JsonResponse({"error": "No scan could be deleted.", "errors": errors}, status=400)

    return JsonResponse({"message": f"Deleted {deleted_count} selected scan(s).", "errors": errors})



@exam_permission_required(["manage", "review"])
@block_review_until_unrecognized_scans_assigned
@require_POST
def save_markers(request: HttpRequest, exam_pk: int):
    exam = Exam.objects.get(pk=exam_pk)
    pages_group = PagesGroup.objects.filter(
        exam=exam, pk=request.POST.get("reviewGroup_pk") or None
    ).first()
    if pages_group is None:
        page_no = int(float(request.POST["page_no"].strip()))
        amc_data_path = get_amc_project_path(exam, True) + "/data/"
        with AmcLayoutDbManager(amc_data_path=amc_data_path) as amc_layout_db_manager:
            question_name = amc_layout_db_manager.get_question_name_by_student_page(
                get_amc_copy_nr(amc_data_path, request.POST["copy_no"]), page_no
            )
        pages_group = PagesGroup.objects.get(exam=exam, group_name=question_name)

    scan_markers, _created = PageMarkers.objects.get_or_create(
        copie_no=request.POST["copy_no"],
        page_no=request.POST["page_no"],
        pages_group=pages_group,
        exam=exam,
    )

    try:
        markers = json.loads(request.POST.get("markers") or "")
    except json.JSONDecodeError:
        return HttpResponseBadRequest("Invalid markers")
    if not isinstance(markers, dict):
        return HttpResponseBadRequest("Invalid markers")

    existing = None
    if scan_markers.markers:
        try:
            existing = json.loads(scan_markers.markers)
        except json.JSONDecodeError:
            existing = None
        if not isinstance(existing, dict):
            existing = None

    new_types = [m.get("typeName") for m in markers.get("markers", []) if isinstance(m, dict)]
    existing_types = [
        m.get("typeName") for m in (existing or {}).get("markers", []) if isinstance(m, dict)
    ]
    existing_has_real = any(t != "HighlightMarker" for t in existing_types)

    allow_highlight_only_replace = request.POST.get("allow_highlight_only_replace") == "true"
    allow_empty_replace = request.POST.get("allow_empty_replace") == "true"

    if new_types:
        # Don't let a highlight-only state overwrite real annotations by accident
        new_only_highlight = all(t == "HighlightMarker" for t in new_types)
        if existing_has_real and new_only_highlight and not allow_highlight_only_replace:
            markers = existing

        fn = (
            request.POST["filename"]
            .replace("/protected/?token=", "")
            .replace("%3A", ":")
        )
        fn = verify_and_get_path(fn)
        if not pathlib.Path(fn).resolve().is_relative_to(
            pathlib.Path(settings.SCANS_ROOT).resolve()
        ):
            # The page was shown with the markers of the other groups burnt in: keep the scan
            fn = (
                build_scan_path_for_copy_page(
                    exam, request.POST["copy_no"], request.POST["page_no"]
                )
                or fn
            )

        scan_markers.markers = json.dumps(markers)
        scan_markers.filename = str(fn).replace(str(settings.BASE_DIR), "../..")
        scan_markers.correctorBoxMarked = any(
            isinstance(m, dict) and m.get("typeName") == "HighlightMarker"
            for m in markers.get("markers", [])
        )
        scan_markers.save()

        page_markers_user, _ = PageMarkersUser.objects.get_or_create(
            pageMarkers=scan_markers, user=request.user
        )
        page_markers_user.modified = timezone.now()
        page_markers_user.save()

        return HttpResponse(scan_markers.correctorBoxMarked)

    # Empty state: keep real annotations unless the client explicitly allows wiping them
    if existing_has_real and not allow_empty_replace:
        scan_markers.markers = json.dumps(existing)
        scan_markers.correctorBoxMarked = "HighlightMarker" in existing_types
        scan_markers.save()
        return HttpResponse(scan_markers.correctorBoxMarked)

    scan_markers.delete()
    return HttpResponse(False)


@exam_permission_required(["manage", "review"])
@block_review_until_unrecognized_scans_assigned
@require_POST
def get_markers_and_comments(request: HttpRequest, exam_pk: int):
    exam = Exam.objects.get(pk=exam_pk)
    data_dict = {}

    copy_no = request.POST["copy_no"]
    page_no = request.POST["page_no"]
    pages_group = get_object_or_404(PagesGroup, pk=request.POST["group_id"], exam=exam)

    # get img signed url; with the markers of the other groups of the page burnt in, if any (read-only)
    background_path = render_review_background(exam, copy_no, page_no, pages_group.pk)
    if background_path:
        scan_url = make_token_for(
            pathlib.Path(background_path)
            .relative_to(settings.MARKED_SCANS_ROOT)
            .as_posix(),
            str(settings.MARKED_SCANS_ROOT),
        )
    else:
        scan_url = get_scan_url(exam, copy_no, page_no)
    data_dict["copyPageUrl"] = scan_url
    scan_markers = PageMarkers.objects.filter(
        copie_no=copy_no, page_no=page_no, exam=exam, pages_group=pages_group
    ).first()

    markers = None
    raw_markers = scan_markers.markers if scan_markers else None
    if isinstance(raw_markers, str) and raw_markers.strip():
        try:
            markers = json.loads(raw_markers)
        except json.JSONDecodeError:
            logger.warning(
                "Invalid markers JSON for exam %s, copy %s, page %s, group %s",
                exam.pk,
                copy_no,
                page_no,
                pages_group.pk,
            )
    elif isinstance(raw_markers, (dict, list)):
        markers = raw_markers  # already deserialized (e.g. JSONField)
    data_dict["markers"] = markers

    corrbox_markers = []
    if not "x" in page_no:
        # Only the boxes of the question of the group: the page may hold other questions
        amc_copy_nr = get_amc_copy_nr(
            get_amc_project_path(exam, True) + "/data/", copy_no
        )
        corrbox_markers = get_amc_marks_positions_data(
            exam, str(amc_copy_nr), float(page_no), pages_group.group_name
        )

    data_dict["correctorBoxes"] = corrbox_markers

    # comments
    comments = PagesGroupComment.objects.filter(
        pages_group=request.POST["group_id"], copy_no=request.POST["copy_no"]
    ).all()
    data_dict["comments"] = [comment.serialize(request.user.id) for comment in comments]
    data_dict["copyPages"] = get_scans_list_by_copy(exam, copy_no)

    return JsonResponse(data_dict)


@exam_permission_required(["manage", "review"])
@block_review_until_unrecognized_scans_assigned
@require_POST
def save_comment(request: HttpRequest, exam_pk: int):
    if "delete" in request.POST:
        get_object_or_404(
            PagesGroupComment,
            pk=request.POST["comment_id"],
            pages_group__exam_id=exam_pk,
        ).delete()

        return HttpResponse("deleted")

    comment_data = json.loads(request.POST["comment"])

    if not comment_data["id"].startswith("c"):
        comment = get_object_or_404(
            PagesGroupComment,
            pk=comment_data["id"],
            pages_group__exam_id=exam_pk,
        )
        comment.content = comment_data["content"]
        comment.modified = timezone.now()
        comment.save()
    else:
        pages_group = get_object_or_404(
            PagesGroup,
            pk=request.POST["group_id"],
            exam_id=exam_pk,
        )
        comment = PagesGroupComment()
        comment.is_new = True
        comment.content = comment_data["content"]
        comment.created = timezone.now()
        comment.user_id = request.user.id
        comment.pages_group = pages_group
        comment.copy_no = request.POST["copy_no"]
        if comment_data["parent"]:
            comment.parent_id = int(comment_data["parent"])
        comment.save()

    logger.info(comment)

    return HttpResponse(comment.id)


@exam_permission_required(["manage", "review"])
@block_review_until_unrecognized_scans_assigned
@require_POST
def update_page_group_markers(request: HttpRequest, exam_pk: int):
    if request.method == "POST":
        exam = Exam.objects.get(pk=exam_pk)
        pages_group = get_object_or_404(
            PagesGroup, pk=request.POST["pages_group_pk"], exam_id=exam_pk
        )
        scan_markers, created = PageMarkers.objects.get_or_create(
            copie_no="CORR-BOX",
            pages_group=pages_group,
            nb_pages=pages_group.nb_pages,
            exam=exam,
        )
        markers = json.loads(request.POST["markers"])
        if markers["markers"]:
            scan_markers.markers = request.POST["markers"]
            scan_markers.filename = request.POST["filename"]
            scan_markers.save()
        else:
            scan_markers.delete()

        # update page markers users entry
        page_markers_user, _created = PageMarkersUser.objects.get_or_create(
            pageMarkers=scan_markers, user=request.user
        )
        page_markers_user.modified = timezone.now()
        page_markers_user.save()

        return HttpResponse("Markers updated successfully")
    else:
        return HttpResponse("Invalid request method", status=405)


@exam_permission_required(["manage", "review"])
@block_review_until_unrecognized_scans_assigned
@require_POST
def review_student_pages_group_is_locked(request: HttpRequest, exam_pk: int):
    if request.method != "POST":
        return HttpResponse("Invalid request method", status=405)

    pages_group_id = request.POST.get("pages_group_id")
    copy_no = request.POST.get("copy_no")
    if not pages_group_id or copy_no is None:
        return HttpResponse(status=400)

    try:
        copy_no_int = int(copy_no)
    except TypeError, ValueError:
        return HttpResponse(status=400)

    pages_group = get_object_or_404(PagesGroup, pk=pages_group_id, exam_id=exam_pk)
    lock_copy_no = str(copy_no_int)
    student_copy_candidates = list(
        dict.fromkeys(
            (
                lock_copy_no,
                str(copy_no).strip(),
                str(copy_no_int).zfill(4),
            )
        )
    )
    student = Student.objects.filter(
        copie_no__in=student_copy_candidates, exam=pages_group.exam
    ).first()

    cleanup_expired_review_locks()

    with transaction.atomic():
        lock = (
            ReviewLock.objects.select_related("user")
            .filter(pages_group=pages_group, copy_no=lock_copy_no)
            .first()
        )

        if lock and lock.user_id != request.user.id:
            return HttpResponse(lock.user.username)

        if lock and lock.user_id == request.user.id:
            ReviewLock.objects.filter(pk=lock.pk).update(updated_at=timezone.now())
        elif not lock:
            try:
                ReviewLock.objects.create(
                    user=request.user,
                    student=student,
                    copy_no=lock_copy_no,
                    pages_group=pages_group,
                )
            except IntegrityError:
                existing_lock = ReviewLock.objects.select_related("user").get(
                    pages_group=pages_group, copy_no=lock_copy_no
                )
                if existing_lock.user_id != request.user.id:
                    return HttpResponse(existing_lock.user.username)
                ReviewLock.objects.filter(pk=existing_lock.pk).update(
                    updated_at=timezone.now()
                )

    # Keep only the current lock for this user.
    ReviewLock.objects.filter(user=request.user).exclude(
        pages_group=pages_group,
        copy_no=lock_copy_no,
    ).delete()

    return HttpResponse("")


@exam_permission_required(["manage", "review"])
@require_POST
def remove_review_user_locks(request: HttpRequest, exam_pk: int):
    if request.method != "POST":
        return HttpResponse("Invalid request method", status=405)

    ReviewLock.objects.filter(user=request.user).delete()
    return HttpResponse("ok")


@exam_permission_required(["manage", "review"])
@block_review_until_unrecognized_scans_assigned
@require_POST
def get_copy_page(request: HttpRequest, exam_pk: int):
    exam = Exam.objects.get(pk=exam_pk)
    copy_nr = request.POST.get("copy_no")
    page_nr = request.POST.get("page_no")

    scan_url = get_scan_url(exam, copy_nr, page_nr)

    return HttpResponse(scan_url)


############ Grading schemes settings
@exam_permission_required(["manage"])
@block_review_until_unrecognized_scans_assigned
def grading_scheme_pages_group(
    request: HttpRequest,
    exam_pk: int,
    pages_group_id: int,
    current_grading_scheme_id=None,
):
    pages_group = get_object_or_404(PagesGroup, pk=pages_group_id, exam_id=exam_pk)
    grading_schemes = QuestionGradingScheme.objects.filter(
        pages_group=pages_group,
        pages_group__use_grading_scheme=True,
    )
    if current_grading_scheme_id:
        current_grading_scheme = get_object_or_404(
            QuestionGradingScheme,
            pk=current_grading_scheme_id,
            pages_group=pages_group,
        )
    else:
        if grading_schemes:
            current_grading_scheme = grading_schemes[0]
        else:
            current_grading_scheme = None
    return render(
        request,
        "review/settings/grading_scheme/_grading_scheme_pages_group.html",
        {
            "exam_selected": pages_group.exam,
            "pages_group": pages_group,
            "grading_schemes": grading_schemes,
            "current_grading_scheme": current_grading_scheme,
        },
    )


@exam_permission_required(["manage"])
@block_review_until_unrecognized_scans_assigned
def grading_scheme_panel(request: HttpRequest, exam_pk: int, grading_scheme_id: int):
    grading_scheme = get_object_or_404(
        QuestionGradingScheme,
        pk=grading_scheme_id,
        pages_group__exam_id=exam_pk,
    )
    scheme_in_use = grading_scheme_has_usage(grading_scheme)

    if request.method == "POST":
        post_data = request.POST.copy()
        error_msg = None
        if scheme_in_use and decimal_value_changed(
            grading_scheme.max_points,
            post_data.get("max_points"),
        ):
            post_data["max_points"] = str(grading_scheme.max_points)
            error_msg = "Max points are locked because this grading scheme has already been used in review."

        grading_scheme_form = GradingSchemeForm(post_data, instance=grading_scheme)
        saved = grading_scheme_form.is_valid()
        if saved:
            grading_scheme_form.save()
            grading_schemes = QuestionGradingScheme.objects.filter(
                pages_group=grading_scheme.pages_group
            )
            return render(
                request,
                "review/settings/grading_scheme/_grading_scheme_pages_group.html",
                {
                    "exam_selected": grading_scheme.pages_group.exam,
                    "pages_group": grading_scheme.pages_group,
                    "grading_schemes": grading_schemes,
                    "current_grading_scheme": grading_scheme,
                    "saved": saved,
                    "error_msg": error_msg,
                },
            )

        return render(
            request,
            "review/settings/grading_scheme/_grading_scheme_panel.html",
            {
                "exam_selected": grading_scheme.pages_group.exam,
                "pages_group": grading_scheme.pages_group,
                "grading_scheme": grading_scheme,
                "grading_scheme_form": grading_scheme_form,
                "error_msg": error_msg,
                "scheme_in_use": scheme_in_use,
            },
        )

    grading_scheme_form = GradingSchemeForm(instance=grading_scheme)
    return render(
        request,
        "review/settings/grading_scheme/_grading_scheme_panel.html",
        {
            "exam_selected": grading_scheme.pages_group.exam,
            "pages_group": grading_scheme.pages_group,
            "grading_scheme": grading_scheme,
            "grading_scheme_form": grading_scheme_form,
            "scheme_in_use": scheme_in_use,
        },
    )


@exam_permission_required(["manage"])
@block_review_until_unrecognized_scans_assigned
def grading_scheme_checkboxes(request: HttpRequest, exam_pk: int, grading_scheme_id):
    grading_scheme = get_object_or_404(
        QuestionGradingScheme,
        pk=grading_scheme_id,
        pages_group__exam_id=exam_pk,
    )
    scheme_in_use = grading_scheme_has_usage(grading_scheme)
    grading_scheme_checkboxes = (
        QuestionGradingSchemeCheckBox.objects.filter(
            questionGradingScheme=grading_scheme, adjustment=False
        )
        .exclude(name="ZERO")
        .order_by("position", "pk")
    )
    error_msg = None
    if request.method == "POST":
        formset = GradingSchemeCheckboxFormSet(
            request.POST, queryset=grading_scheme_checkboxes.all()
        )
        saved = formset.is_valid()
        if saved:
            blocked_points_change = False
            for form in formset:
                if not form.cleaned_data:
                    continue

                checkbox = form.instance
                checkbox.name = form.cleaned_data["name"]
                checkbox.description = form.cleaned_data.get("description", "")
                checkbox.position = form.cleaned_data["position"]
                if scheme_in_use:
                    if decimal_value_changed(
                        checkbox.points, form.cleaned_data.get("points")
                    ):
                        blocked_points_change = True
                else:
                    checkbox.points = form.cleaned_data["points"]
                checkbox.save()

            if blocked_points_change:
                error_msg = "Checkbox points are locked because this grading scheme has already been used in review."

            formset = GradingSchemeCheckboxFormSet(
                queryset=grading_scheme_checkboxes.all(),
                initial=[{"id": None, "name": "new", "points": 0}],
            )
        else:
            logger.warning(formset.errors)
            error_msg = "Some grading scheme checkbox values are invalid."
    else:
        formset = GradingSchemeCheckboxFormSet(
            queryset=grading_scheme_checkboxes.all(),
            initial=[{"id": None, "name": "new", "points": 0}],
        )
        saved = False

    if scheme_in_use:
        for form in formset.forms:
            form.fields["points"].widget.attrs["readonly"] = True

    points = QuestionGradingSchemeCheckBox.objects.filter(
        questionGradingScheme=grading_scheme
    ).aggregate(points__sum=Sum("points"))["points__sum"]

    return render(
        request,
        "review/settings/grading_scheme/_grading_scheme_checkboxes.html",
        {
            "exam_selected": grading_scheme.pages_group.exam,
            "grading_scheme": grading_scheme,
            "grading_scheme_checkboxes_formset": formset,
            "saved": saved,
            "points": points,
            "error_msg": error_msg,
            "scheme_in_use": scheme_in_use,
        },
    )


@exam_permission_required(["manage"])
@block_review_until_unrecognized_scans_assigned
@require_POST
def add_new_grading_scheme_checkbox(
    request: HttpRequest, exam_pk: int, grading_scheme_id
):
    grading_scheme = get_object_or_404(
        QuestionGradingScheme,
        pk=grading_scheme_id,
        pages_group__exam_id=exam_pk,
    )
    scheme_in_use = grading_scheme_has_usage(grading_scheme)
    points = QuestionGradingSchemeCheckBox.objects.filter(
        questionGradingScheme=grading_scheme
    ).aggregate(points__sum=Sum("points"))["points__sum"]
    error_msg = None

    if scheme_in_use:
        error_msg = "Checkboxes are locked and cannot be added because this grading scheme has already been used in review."
    else:
        QuestionGradingSchemeCheckBox.objects.create(
            questionGradingScheme=grading_scheme,
            name="NEW",
            points=0,
        )
    # Return the UPDATED partial
    grading_scheme_checkboxes = QuestionGradingSchemeCheckBox.objects.filter(
        questionGradingScheme=grading_scheme, adjustment=False
    ).exclude(name="ZERO")
    formset = GradingSchemeCheckboxFormSet(
        queryset=grading_scheme_checkboxes.all(),
        initial=[{"id": None, "name": "new", "points": 0}],
    )
    saved = False

    return render(
        request,
        "review/settings/grading_scheme/_grading_scheme_checkboxes.html",
        {
            "exam_selected": grading_scheme.pages_group.exam,
            "grading_scheme": grading_scheme,
            "grading_scheme_checkboxes_formset": formset,
            "saved": saved,
            "points": points,
            "error_msg": error_msg,
            "scheme_in_use": scheme_in_use,
        },
    )


@exam_permission_required(["manage"])
@block_review_until_unrecognized_scans_assigned
@require_POST
def delete_grading_scheme_checkbox(
    request: HttpRequest, exam_pk: int, grading_scheme_checkbox_id
):
    grading_scheme_checkbox = get_object_or_404(
        QuestionGradingSchemeCheckBox,
        pk=grading_scheme_checkbox_id,
        questionGradingScheme__pages_group__exam_id=exam_pk,
    )
    grading_scheme = grading_scheme_checkbox.questionGradingScheme
    scheme_in_use = grading_scheme_has_usage(grading_scheme)
    error_msg = None
    if scheme_in_use:
        error_msg = "Checkboxes are locked and cannot be deleted because this grading scheme has already been used in review."
    else:
        grading_scheme_checkbox.delete()
    points = QuestionGradingSchemeCheckBox.objects.filter(
        questionGradingScheme=grading_scheme
    ).aggregate(points__sum=Sum("points"))["points__sum"]
    grading_scheme_checkboxes = QuestionGradingSchemeCheckBox.objects.filter(
        questionGradingScheme=grading_scheme, adjustment=False
    ).exclude(name="ZERO")
    formset = GradingSchemeCheckboxFormSet(
        queryset=grading_scheme_checkboxes.all(),
        initial=[{"id": None, "name": "new", "points": 1}],
    )
    saved = False

    return render(
        request,
        "review/settings/grading_scheme/_grading_scheme_checkboxes.html",
        {
            "exam_selected": grading_scheme.pages_group.exam,
            "grading_scheme": grading_scheme,
            "grading_scheme_checkboxes_formset": formset,
            "saved": saved,
            "points": points,
            "error_msg": error_msg,
            "scheme_in_use": scheme_in_use,
        },
    )


@exam_permission_required(["manage"])
@block_review_until_unrecognized_scans_assigned
@require_POST
def add_new_grading_scheme(request: HttpRequest, exam_pk: int, pages_group_id):
    pages_group = get_object_or_404(PagesGroup, pk=pages_group_id, exam_id=exam_pk)
    exam = get_object_or_404(Exam, pk=exam_pk)
    amc_data_path = get_amc_project_path(exam, True) + "/data/"
    with AmcScoringDbManager(amc_data_path=amc_data_path) as amc_db:
        max_points = float(amc_db.get_question_max_points(pages_group.group_name, None))

    grading_scheme = QuestionGradingScheme.objects.create(
        pages_group=pages_group,
        name="NEW",
        max_points=max_points,
    )

    # create adjustment, zero checkboxes
    QuestionGradingSchemeCheckBox.objects.create(
        questionGradingScheme=grading_scheme,
        name="ADJ",
        description="Adjustment",
        points=0,
        adjustment=True,
    )
    QuestionGradingSchemeCheckBox.objects.create(
        questionGradingScheme=grading_scheme,
        name="ZERO",
        description="Zero",
        points=0,
        adjustment=False,
    )

    grading_schemes = QuestionGradingScheme.objects.filter(
        pages_group_id=pages_group_id
    )
    pages_group = get_object_or_404(PagesGroup, pk=pages_group_id, exam_id=exam_pk)
    return render(
        request,
        "review/settings/grading_scheme/_grading_scheme_pages_group.html",
        {
            "exam_selected": pages_group.exam,
            "pages_group": pages_group,
            "grading_schemes": grading_schemes,
            "current_grading_scheme": grading_scheme,
        },
    )


@exam_permission_required(["manage"])
@block_review_until_unrecognized_scans_assigned
@require_POST
def delete_grading_scheme(request: HttpRequest, exam_pk: int, grading_scheme_id):
    grading_scheme = get_object_or_404(
        QuestionGradingScheme,
        pk=grading_scheme_id,
        pages_group__exam_id=exam_pk,
    )
    pages_group = grading_scheme.pages_group
    error_msg = None
    if grading_scheme_has_usage(grading_scheme):
        error_msg = "This grading scheme is locked and cannot be deleted because it is already used in review."
    else:
        grading_scheme.delete()
    grading_schemes = pages_group.gradingSchemes.all()
    if grading_schemes:
        current_grading_scheme = grading_schemes[0]
    else:
        current_grading_scheme = None

    return render(
        request,
        "review/settings/grading_scheme/_grading_scheme_pages_group.html",
        {
            "exam_selected": pages_group.exam,
            "pages_group": pages_group,
            "grading_schemes": grading_schemes,
            "current_grading_scheme": current_grading_scheme,
            "error_msg": error_msg,
        },
    )


@exam_permission_required(["manage", "review"])
@block_review_until_unrecognized_scans_assigned
def review_grading_scheme_panel(
    request: HttpRequest, exam_pk: int, grading_scheme_id: int, copy_nr: str
) -> HttpResponse:
    grading_scheme = get_object_or_404(
        QuestionGradingScheme,
        pk=grading_scheme_id,
        pages_group__exam_id=exam_pk,
    )
    grading_scheme = get_shown_grading_scheme(grading_scheme, copy_nr)

    points = get_question_points(grading_scheme, copy_nr)
    student_report_note, note_enabled = get_student_report_note(
        grading_scheme.pages_group, copy_nr
    )
    graded = PagesGroupGradingSchemeCheckedBox.objects.filter(
        pages_group=grading_scheme.pages_group,
        copy_nr=copy_nr,
    ).exists()

    view_context = ViewContext(exam=grading_scheme.pages_group.exam)
    view_context.update(
        grading_scheme=grading_scheme,
        current_grading_scheme=grading_scheme,
        graded=graded,
        copy_nr=copy_nr,
        points=points,
        student_report_note=student_report_note,
        student_report_note_enabled=note_enabled,
    )

    resp = render(
        request, "review/_review_grading_scheme_panel.html", view_context.as_dict()
    )

    # Tell the client which scheme is actually shown, its points and its correction box
    resp["X-Used-Grading-Scheme-Id"] = str(grading_scheme.id)
    resp["X-Points"] = str(points)
    resp["X-Corr-Box-Index"] = str(get_review_corr_box_index(grading_scheme, copy_nr))

    return resp


@exam_permission_required(["manage", "review"])
@block_review_until_unrecognized_scans_assigned
def review_grading_scheme_checkboxes(
    request: HttpRequest, exam_pk: int, grading_scheme_id: int, copy_nr: str
) -> HttpResponse:
    grading_scheme = get_object_or_404(
        QuestionGradingScheme,
        pk=grading_scheme_id,
        pages_group__exam_id=exam_pk,
    )
    student_report_note, note_enabled = get_student_report_note(
        grading_scheme.pages_group, copy_nr
    )
    
    view_context = ViewContext(
        exam_pk=grading_scheme.pages_group.exam.pk
    )

    checkboxes = get_grading_scheme_checkboxes(
        grading_scheme.id, copy_nr
    )

    view_context.update(
        grading_scheme=grading_scheme,
        # ZERO is shown as a button above the table, not as a row
        grading_scheme_checkboxes=[c for c in checkboxes if c["name"] != "ZERO"],
        zero_checkbox=next((c for c in checkboxes if c["name"] == "ZERO"), None),
        student_report_note=student_report_note,
        student_report_note_enabled=note_enabled,
        full_points_given=has_full_points(grading_scheme, copy_nr),
    )
    

    return render(
        request,
        "review/_review_grading_scheme_checkboxes.html",
        view_context.as_dict()
    )


@exam_permission_required(["manage", "review"])
@block_review_until_unrecognized_scans_assigned
@require_POST
def save_pages_group_student_report_note(request: HttpRequest, exam_pk: int):
    pages_group_id = request.POST.get("pages_group_id")
    copy_nr = request.POST.get("copy_nr")
    content = request.POST.get("content", "")

    if not pages_group_id or str(copy_nr) in ("", "None", "0"):
        return HttpResponse(status=400)

    pages_group = get_object_or_404(PagesGroup, pk=int(pages_group_id), exam_id=exam_pk)
    note = content.strip()
    if note == "":
        PagesGroupStudentReportNote.objects.filter(
            pages_group=pages_group,
            copy_nr=copy_nr,
        ).delete()
    else:
        student_report_note, _ = PagesGroupStudentReportNote.objects.get_or_create(
            pages_group=pages_group,
            copy_nr=copy_nr,
        )
        student_report_note.content = content
        student_report_note.user = request.user
        student_report_note.save()

    return HttpResponse("ok")


@exam_permission_required(["manage", "review"])
@block_review_until_unrecognized_scans_assigned
@require_POST
def update_pages_group_check_box(request: HttpRequest, exam_pk: int):
    copy_nr = request.POST.get("copy_nr")
    item_id_str = request.POST.get("item_id")
    checked = request.POST.get("checked") == "true"
    pages_group = get_object_or_404(
        PagesGroup, pk=int(request.POST.get("pages_group_id")), exam_id=exam_pk
    )
    adjustment = request.POST.get("adjustment")
    zero = request.POST.get("zero") == "true"
    full = request.POST.get("full") == "true"
    if adjustment == "":
        adjustment = 0
    grading_scheme = get_object_or_404(
        QuestionGradingScheme,
        pk=int(request.POST.get("grading_scheme_id")),
        pages_group__exam_id=exam_pk,
    )
    if grading_scheme.pages_group_id != pages_group.id:
        return HttpResponse("Invalid grading scheme for pages group", status=400)
    points_rnd = ""

    if (zero and checked) or full:
        PagesGroupGradingSchemeCheckedBox.objects.filter(
            pages_group=pages_group, copy_nr=copy_nr
        ).all().delete()

    points_before = float(get_question_points(grading_scheme, copy_nr))

    item_id_split = item_id_str.split("-")
    item_id = item_id_split[2]
    ref = item_id_split[1]
    if checked:
        # if adjustment != '':
        if full:
            grading_scheme_checkboxes = QuestionGradingSchemeCheckBox.objects.filter(
                questionGradingScheme=grading_scheme
            ).exclude(name__in=("ZERO", "ADJ"))
            for gsc in grading_scheme_checkboxes:
                if not gsc.name in ("ADJ", "ZERO"):
                    PagesGroupGradingSchemeCheckedBox.objects.create(
                        pages_group=pages_group,
                        gradingSchemeCheckBox=gsc,
                        copy_nr=copy_nr,
                        adjustment=adjustment,
                        user=request.user,
                    )
        else:
            if ref == "gsc":
                pggscb, _create = (
                    PagesGroupGradingSchemeCheckedBox.objects.get_or_create(
                        pages_group=pages_group,
                        copy_nr=copy_nr,
                        gradingSchemeCheckBox_id=item_id,
                    )
                )
            else:
                pggscb, _create = (
                    PagesGroupGradingSchemeCheckedBox.objects.get_or_create(
                        id=item_id, pages_group=pages_group, copy_nr=copy_nr
                    )
                )

            pggscb.adjustment = adjustment
            pggscb.user = request.user
            pggscb.save()

        if not zero and checked:
            try:
                PagesGroupGradingSchemeCheckedBox.objects.get(
                    pages_group=pages_group,
                    copy_nr=copy_nr,
                    gradingSchemeCheckBox__name="ZERO",
                ).delete()
            except PagesGroupGradingSchemeCheckedBox.DoesNotExist:
                pass
    else:
        try:
            if ref == "gsc":
                PagesGroupGradingSchemeCheckedBox.objects.get(
                    pages_group=pages_group,
                    copy_nr=copy_nr,
                    gradingSchemeCheckBox_id=item_id,
                ).delete()
            else:
                if not full:
                    PagesGroupGradingSchemeCheckedBox.objects.get(
                        id=item_id, pages_group=pages_group, copy_nr=copy_nr
                    ).delete()
        except PagesGroupGradingSchemeCheckedBox.DoesNotExist:
            pass

    PagesGroupGradingSchemeCheckedBox.objects.filter(
        pages_group=pages_group,
        copy_nr=copy_nr,
    ).update(user_id=request.user.id)

    marked = PagesGroupGradingSchemeCheckedBox.objects.filter(
        pages_group=pages_group,
        copy_nr=copy_nr,
    ).exists()

    points = float(get_question_points(grading_scheme, copy_nr))
    if points > grading_scheme.max_points:
        points = float(grading_scheme.max_points)

    exam = Exam.objects.get(pk=exam_pk)
    layout = get_amc_question_layout_and_marks(exam, copy_nr, pages_group)
    max_points = layout["max_points"]
    amc_corr_boxes = layout["amc_corr_boxes"]

    if points > 0:
        nb_boxes = len(amc_corr_boxes) / 4 - 1
        if nb_boxes > 0 and max_points > 0:
            points_per_box = max_points / nb_boxes
            box_to_check = math.floor(points / points_per_box + 0.5)
            points_rnd = box_to_check * points_per_box
        else:
            box_to_check = -1
            points_rnd = points
    else:
        points_rnd = 0
        if zero and checked:
            box_to_check = 0
        else:
            box_to_check = -1
    return JsonResponse(
        {
            "boxToCheck": box_to_check,
            "points": points_rnd,
            "maxPoints": max_points,
            "marked": marked,
        }
    )
