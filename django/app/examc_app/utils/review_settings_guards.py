from decimal import Decimal, InvalidOperation

from django.db.models import Exists, OuterRef, Q

from examc_app.models import (
    PageMarkers,
    PagesGroup,
    PagesGroupComment,
    PagesGroupGradingSchemeCheckedBox,
    PagesGroupStudentReportNote,
)

IMMUTABLE_PAGES_GROUP_FIELDS = ("group_name", "nb_pages", "use_grading_scheme")


def decimal_value_changed(current_value, new_raw_value) -> bool:
    if new_raw_value is None:
        return False
    try:
        new_value = Decimal(str(new_raw_value))
    except (InvalidOperation, TypeError, ValueError):
        return True
    return Decimal(current_value) != new_value


def _review_activity() -> Q:
    """
    Matches the pages groups that have been reviewed: markers drawn on a student's copy (the correction box
    doesn't count), a comment, a checked grading scheme box or a student report note.
    Such a group is locked: its question, pages and grading scheme switch can't change, and it can't be deleted.
    """
    group = OuterRef("pk")
    return (
        Q(Exists(
            PageMarkers.objects
            .filter(pages_group=group)
            .exclude(copie_no="CORR-BOX")
            .exclude(markers__isnull=True)
            .exclude(markers="")
        ))
        | Q(Exists(PagesGroupComment.objects.filter(pages_group=group)))
        | Q(Exists(PagesGroupGradingSchemeCheckedBox.objects.filter(pages_group=group)))
        | Q(Exists(PagesGroupStudentReportNote.objects.filter(pages_group=group)))
    )


def locked_pages_group_ids(exam) -> set[int]:
    """The ids of the exam's pages groups that have review activity, in one query."""
    return set(
        PagesGroup.objects.filter(exam=exam).filter(_review_activity()).values_list("pk", flat=True)
    )


def pages_group_has_review_activity(pages_group: PagesGroup) -> bool:
    return PagesGroup.objects.filter(pk=pages_group.pk).filter(_review_activity()).exists()


def exam_has_review_activity(exam) -> bool:
    return PagesGroup.objects.filter(exam=exam).filter(_review_activity()).exists()


def pages_group_settings_changed(existing_group, updated_group) -> bool:
    return any(
        getattr(existing_group, field_name) != getattr(updated_group, field_name)
        for field_name in IMMUTABLE_PAGES_GROUP_FIELDS
    )


def pages_group_name_available(exam, group_name: str, exclude_pages_group_id=None) -> bool:
    queryset = PagesGroup.objects.filter(exam=exam, group_name=group_name)
    if exclude_pages_group_id is not None:
        queryset = queryset.exclude(pk=exclude_pages_group_id)
    return not queryset.exists()


def grading_scheme_has_usage(grading_scheme) -> bool:
    return PagesGroupGradingSchemeCheckedBox.objects.filter(
        gradingSchemeCheckBox__questionGradingScheme=grading_scheme
    ).exists()


def grading_scheme_checkbox_has_usage(grading_scheme_checkbox) -> bool:
    return PagesGroupGradingSchemeCheckedBox.objects.filter(
        gradingSchemeCheckBox=grading_scheme_checkbox
    ).exists()
