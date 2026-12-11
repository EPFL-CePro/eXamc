from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import Group, User
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from PIL import Image

from examc_app.models import (
    AcademicYear,
    Exam,
    ExamUser,
    Semester,
    UnrecognizedReviewScan,
)
from examc_app.services.exam.paths import get_exam_scans_dir
from examc_app.services.review.unrecognized_scans import (
    build_unrecognized_review_scan_context,
)
from examc_app.utils.review_functions import (
    assign_unrecognized_review_scan_file,
    delete_unrecognized_review_scan_file,
    get_scan_relative_path,
    split_scans_by_copy,
)


class DummyProgressRecorder:
    def set_progress(self, *args, **kwargs):
        return None


def qr_payload(payload):
    return SimpleNamespace(type="QRCODE", data=payload.encode("utf-8"))


class UnrecognizedReviewScansTestCase(TestCase):
    def assertJson(self, response, status_code: int) -> dict:
        """Checks the response's status and that it's JSON, and returns its body."""
        self.assertEqual(response.status_code, status_code, response.content)
        self.assertEqual(response["Content-Type"], "application/json")
        return response.json()

    def unresolved_scans(self):
        """The exam's scans still to assign or delete: the page starts the AMC import when there are none."""
        return UnrecognizedReviewScan.objects.filter(exam=self.exam, resolved=False)

    def setUp(self):
        self.scans_root = TemporaryDirectory()
        self.extract_root = TemporaryDirectory()
        self.addCleanup(self.scans_root.cleanup)
        self.addCleanup(self.extract_root.cleanup)

        self.settings_override = override_settings(SCANS_ROOT=self.scans_root.name)
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)

        self.year = AcademicYear.objects.create(code="2025-2026", name="2025-2026")
        self.semester = Semester.objects.create(code=1, name="Autumn")
        self.exam = Exam.objects.create(
            code="TEST-EXAM",
            name="Test Exam",
            semester=self.semester,
            year=self.year,
            date=date(2026, 1, 20),
        )
        self.user = User.objects.create_user(username="manager")

    def write_upload_file(self, filename):
        path = Path(self.extract_root.name) / filename
        # The splitter checks the image format before decoding QR codes.
        Image.new("RGB", (10, 10), "white").save(path, format="JPEG")
        return path

    def create_unrecognized_scan(self, filename="unrecognized_000001.jpg"):
        unrecognized_dir = get_exam_scans_dir(self.exam) / "unrecognized"
        unrecognized_dir.mkdir(parents=True, exist_ok=True)
        scan_path = unrecognized_dir / filename
        scan_path.write_bytes(b"scan")
        return UnrecognizedReviewScan.objects.create(
            exam=self.exam,
            relative_path=get_scan_relative_path(scan_path),
            filename=filename,
            original_filename="upload.jpg",
            upload_order=1,
        )

    def create_copy_file(self, copy_no, page_token):
        copy_dir = get_exam_scans_dir(self.exam) / copy_no
        copy_dir.mkdir(parents=True, exist_ok=True)
        scan_path = copy_dir / f"copy_{copy_no}_{page_token}.jpg"
        scan_path.write_bytes(b"scan")
        return scan_path

    def run_split_with_decode_results(self, decode_results):
        for filename in ("page_001.jpg", "page_002.jpg", "page_003.jpg"):
            self.write_upload_file(filename)
        with (
            patch("examc_app.utils.review_functions.cv2.imread", return_value=object()),
            patch("examc_app.utils.review_functions.pyzbar.decode", side_effect=decode_results),
        ):
            return split_scans_by_copy(
                self.exam,
                self.extract_root.name,
                DummyProgressRecorder(),
                process_count=3,
                process_number=0,
            )

    def test_missing_qr_creates_unrecognized_scan_with_previous_and_next_context(self):
        self.run_split_with_decode_results([
            [qr_payload("eXamcQRC,2,012")],
            [],
            [qr_payload("eXamcQRC,2,013")],
        ])

        scan = UnrecognizedReviewScan.objects.get(exam=self.exam)
        self.assertEqual(scan.previous_copy_no, "0002")
        self.assertEqual(scan.previous_page_no, "012")
        self.assertTrue(scan.previous_relative_path.endswith("/0002/copy_0002_012.jpg"))
        self.assertEqual(scan.next_copy_no, "0002")
        self.assertEqual(scan.next_page_no, "013")
        self.assertTrue(scan.next_relative_path.endswith("/0002/copy_0002_013.jpg"))
        self.assertTrue(scan.relative_path.endswith("/unrecognized/unrecognized_000002.jpg"))

    def test_invalid_qr_is_treated_as_unrecognized_scan(self):
        self.run_split_with_decode_results([
            [qr_payload("OtherQRCode,2,012")],
            [qr_payload("eXamcQRC,2,012")],
            [qr_payload("eXamcQRC,2,013")],
        ])

        scan = UnrecognizedReviewScan.objects.get(exam=self.exam)
        self.assertEqual(scan.previous_copy_no, "")
        self.assertEqual(scan.next_copy_no, "0002")
        self.assertEqual(scan.next_page_no, "012")

    def test_page_of_another_exam_is_treated_as_unrecognized_scan(self):
        other = Exam.objects.create(code="OTHER-EXAM", name="Other", semester=self.semester, year=self.year)
        self.run_split_with_decode_results([
            [qr_payload(f"eXamcQRC2,{self.exam.pk},TEST-EXAM,20260120,2,01")],
            [qr_payload(f"eXamcQRC2,{other.pk},OTHER-EXAM,20260120,2,02")],
            # Compiled outside eXamc: checked with the code and the date
            [qr_payload("eXamcQRC2,,TEST-EXAM,20260120,2,03")],
        ])

        scan = UnrecognizedReviewScan.objects.get(exam=self.exam)
        self.assertEqual((scan.previous_page_no, scan.next_page_no), ("01", "03"))
        self.assertEqual(scan.reason, "page of another exam (OTHER-EXAM of 20260120)")
        self.assertEqual(build_unrecognized_review_scan_context(self.exam)[0]["reason"], scan.reason)

    def test_copy_id_that_isnt_a_number_is_treated_as_unrecognized_scan(self):
        self.run_split_with_decode_results([
            [qr_payload("CePROExamsQRC,6,07")],
            [qr_payload("CePROExamsQRC,F-6,07")],
            [qr_payload("CePROExamsQRC,6,08")],
        ])

        scan = UnrecognizedReviewScan.objects.get(exam=self.exam)
        self.assertEqual((scan.previous_page_no, scan.next_page_no), ("07", "08"))
        self.assertEqual(scan.reason, "copy ID in the QR code isn't a positive number")
        self.assertNotIn("F-6", scan.reason)
        # The page with ID F-6 didn't land in copy 0006 with the pages of ID 6
        self.assertEqual(
            sorted(p.name for p in (get_exam_scans_dir(self.exam) / "0006").iterdir()),
            ["copy_0006_07.jpg", "copy_0006_08.jpg"],
        )
        # Its reserved copy (F-6 -> 9006006) and its page are suggested
        self.assertEqual((scan.detected_copy_no, scan.detected_page_no), ("9006006", "07"))
        row = build_unrecognized_review_scan_context(self.exam)[0]
        self.assertEqual(
            (row["assignment_copy_no"], row["assignment_page_no"], row["assignment_mode"]),
            ("9006006", "07", UnrecognizedReviewScan.ASSIGNMENT_MODE_NORMAL),
        )
        self.assertTrue(row["detected"])
        self.assertIn("F-6", row["suggestion"])

    def test_copy_id_without_reserved_copy_suggests_only_the_page(self):
        self.run_split_with_decode_results([
            [qr_payload("CePROExamsQRC,6,07")],
            [qr_payload("CePROExamsQRC,Ada Lovelace,07")],
            [qr_payload("CePROExamsQRC,6,08")],
        ])

        scan = UnrecognizedReviewScan.objects.get(exam=self.exam)
        self.assertEqual((scan.detected_copy_no, scan.detected_page_no), ("", "07"))
        self.assertNotIn("Ada", build_unrecognized_review_scan_context(self.exam)[0]["suggestion"])

    def test_assignment_creates_a_reserved_copy(self):
        scan = self.create_unrecognized_scan()

        assign_unrecognized_review_scan_file(
            scan,
            copy_no="9006006",
            page_no="7",
            assignment_mode=UnrecognizedReviewScan.ASSIGNMENT_MODE_NORMAL,
            resolved_by=self.user,
        )

        self.assertTrue((get_exam_scans_dir(self.exam) / "9006006" / "copy_9006006_07.jpg").exists())

    def test_assignment_doesnt_create_an_ordinary_copy(self):
        scan = self.create_unrecognized_scan()

        with self.assertRaisesMessage(ValueError, "Copy 0099 does not exist."):
            assign_unrecognized_review_scan_file(
                scan,
                copy_no="99",
                page_no="7",
                assignment_mode=UnrecognizedReviewScan.ASSIGNMENT_MODE_NORMAL,
                resolved_by=self.user,
            )
        self.assertFalse((get_exam_scans_dir(self.exam) / "0099").exists())

    def test_unrecognized_scan_context_uses_canonical_protected_url(self):
        scan = self.create_unrecognized_scan()

        rows = build_unrecognized_review_scan_context(self.exam)

        self.assertEqual(rows[0]["id"], scan.pk)
        self.assertTrue(rows[0]["scan_url"].startswith("/protected/?token="))

    def test_normal_assignment_moves_scan_to_missing_page(self):
        self.create_copy_file("0052", "012")
        self.create_copy_file("0052", "014")
        scan = self.create_unrecognized_scan()

        assigned_scan = assign_unrecognized_review_scan_file(
            scan,
            copy_no="52",
            page_no="13",
            assignment_mode=UnrecognizedReviewScan.ASSIGNMENT_MODE_NORMAL,
            resolved_by=self.user,
        )

        destination = get_exam_scans_dir(self.exam) / "0052" / "copy_0052_013.jpg"
        self.assertTrue(destination.exists())
        self.assertFalse((get_exam_scans_dir(self.exam) / "unrecognized").exists())
        assigned_scan.refresh_from_db()
        self.assertTrue(assigned_scan.resolved)
        self.assertEqual(assigned_scan.resolved_by, self.user)
        self.assertEqual(assigned_scan.assigned_copy_no, "0052")
        self.assertEqual(assigned_scan.assigned_page_no, "013")
        self.assertEqual(assigned_scan.assigned_mode, UnrecognizedReviewScan.ASSIGNMENT_MODE_NORMAL)
        self.assertTrue(assigned_scan.assigned_relative_path.endswith("/0052/copy_0052_013.jpg"))

    def test_extra_assignment_uses_next_available_suffix(self):
        self.create_copy_file("0075", "016")
        self.create_copy_file("0075", "016.1")
        scan = self.create_unrecognized_scan()

        assigned_scan = assign_unrecognized_review_scan_file(
            scan,
            copy_no="75",
            page_no="16",
            assignment_mode=UnrecognizedReviewScan.ASSIGNMENT_MODE_EXTRA,
            resolved_by=self.user,
        )

        destination = get_exam_scans_dir(self.exam) / "0075" / "copy_0075_016.2.jpg"
        self.assertTrue(destination.exists())
        assigned_scan.refresh_from_db()
        self.assertTrue(assigned_scan.resolved)
        self.assertEqual(assigned_scan.assigned_copy_no, "0075")
        self.assertEqual(assigned_scan.assigned_page_no, "016")
        self.assertEqual(assigned_scan.assigned_mode, UnrecognizedReviewScan.ASSIGNMENT_MODE_EXTRA)
        self.assertTrue(assigned_scan.assigned_relative_path.endswith("/0075/copy_0075_016.2.jpg"))

    def test_normal_assignment_does_not_overwrite_existing_page(self):
        self.create_copy_file("0052", "013")
        scan = self.create_unrecognized_scan()

        with self.assertRaisesMessage(ValueError, "already exists"):
            assign_unrecognized_review_scan_file(
                scan,
                copy_no="52",
                page_no="13",
                assignment_mode=UnrecognizedReviewScan.ASSIGNMENT_MODE_NORMAL,
                resolved_by=self.user,
            )

        scan.refresh_from_db()
        self.assertFalse(scan.resolved)

    def test_delete_removes_file_and_keeps_resolution_record(self):
        scan = self.create_unrecognized_scan()
        copy_path = self.create_copy_file("0001", "01")

        deleted_scan = delete_unrecognized_review_scan_file(scan, resolved_by=self.user)

        deleted_scan.refresh_from_db()
        self.assertFalse((Path(self.scans_root.name) / scan.relative_path).exists())
        self.assertFalse((get_exam_scans_dir(self.exam) / "unrecognized").exists())
        self.assertTrue(copy_path.exists())
        self.assertTrue(deleted_scan.resolved)
        self.assertEqual(deleted_scan.resolved_by, self.user)
        self.assertIsNotNone(deleted_scan.deleted_at)
        self.assertEqual(deleted_scan.deleted_at, deleted_scan.resolved_at)
        self.assertEqual(deleted_scan.assigned_mode, "")
        self.assertEqual(deleted_scan.filename, scan.filename)
        self.assertEqual(build_unrecognized_review_scan_context(self.exam), [])

    def test_delete_leaves_other_unrecognized_files(self):
        scan = self.create_unrecognized_scan()
        other_scan = self.create_unrecognized_scan("unrecognized_000002.jpg")

        delete_unrecognized_review_scan_file(scan, resolved_by=self.user)

        self.assertTrue((Path(self.scans_root.name) / other_scan.relative_path).exists())
        self.assertEqual([row["id"] for row in build_unrecognized_review_scan_context(self.exam)], [other_scan.pk])

    def test_delete_can_resolve_an_already_missing_file(self):
        scan = self.create_unrecognized_scan()
        (Path(self.scans_root.name) / scan.relative_path).unlink()

        delete_unrecognized_review_scan_file(scan, resolved_by=self.user)

        scan.refresh_from_db()
        self.assertTrue(scan.resolved)
        self.assertIsNotNone(scan.deleted_at)

    def test_delete_rechecks_resolution_after_assignment(self):
        scan = self.create_unrecognized_scan()
        self.create_copy_file("0001", "01")
        assigned_scan = assign_unrecognized_review_scan_file(scan, "1", "2", "normal", self.user)

        with self.assertRaisesMessage(ValueError, "already been assigned or deleted"):
            delete_unrecognized_review_scan_file(scan, resolved_by=self.user)

        self.assertTrue((Path(self.scans_root.name) / assigned_scan.assigned_relative_path).exists())
        scan.refresh_from_db()
        self.assertIsNone(scan.deleted_at)

    def test_delete_rejects_paths_outside_exam_unrecognized_directory(self):
        scan = self.create_unrecognized_scan()
        copy_path = self.create_copy_file("0001", "01")
        outside_path = self.write_upload_file("unrelated.jpg")
        other_exam_path = Path(self.scans_root.name) / "other-exam" / "unrecognized" / "scan.jpg"
        other_exam_path.parent.mkdir(parents=True)
        other_exam_path.write_bytes(b"other exam scan")

        for path in (copy_path, outside_path, other_exam_path):
            with self.subTest(path=path):
                scan.relative_path = str(path)
                scan.save(update_fields=["relative_path"])
                with self.assertRaisesMessage(ValueError, "outside this exam's unrecognized directory"):
                    delete_unrecognized_review_scan_file(scan, resolved_by=self.user)
                self.assertTrue(path.exists())
                scan.refresh_from_db()
                self.assertFalse(scan.resolved)

    def test_delete_rejects_symlink(self):
        scan = self.create_unrecognized_scan()
        source_path = Path(self.scans_root.name) / scan.relative_path
        other_scan = self.create_unrecognized_scan("unrecognized_000002.jpg")
        target_path = Path(self.scans_root.name) / other_scan.relative_path
        source_path.unlink()
        source_path.symlink_to(target_path)

        with self.assertRaisesMessage(ValueError, "outside this exam's unrecognized directory"):
            delete_unrecognized_review_scan_file(scan, resolved_by=self.user)

        self.assertTrue(target_path.exists())

    def test_delete_file_error_preserves_unresolved_record(self):
        scan = self.create_unrecognized_scan()

        with patch.object(Path, "unlink", side_effect=PermissionError("Access denied")):
            with self.assertRaises(PermissionError):
                delete_unrecognized_review_scan_file(scan, resolved_by=self.user)

        scan.refresh_from_db()
        self.assertFalse(scan.resolved)
        self.assertIsNone(scan.deleted_at)
        self.assertIsNone(scan.resolved_by)
        self.assertTrue((Path(self.scans_root.name) / scan.relative_path).exists())

    def login_manager(self):
        group, _ = Group.objects.get_or_create(name="scan-managers")
        ExamUser.objects.create(exam=self.exam, user=self.user, group=group)
        self.client.force_login(self.user, backend="django.contrib.auth.backends.ModelBackend")

    @override_settings(EXAM_PERMISSION_GROUP_NAMES={"manage": ["scan-managers"]})
    def test_delete_view_starts_amc_after_last_scan_without_assignment_fields(self):
        self.login_manager()
        scan = self.create_unrecognized_scan()

        response = self.client.post(
            reverse("delete_unrecognized_review_scan", args=[self.exam.pk]), {"scan_id": scan.pk},
        )

        body = self.assertJson(response, 200)
        self.assertEqual(body["message"], f"Deleted {scan.filename}.")
        self.assertFalse(self.unresolved_scans().exists())

        scan.refresh_from_db()
        self.assertEqual(scan.resolved_by, self.user)
        self.assertIsNotNone(scan.deleted_at)

    @override_settings(EXAM_PERMISSION_GROUP_NAMES={"manage": ["scan-managers"]})
    def test_delete_view_waits_for_remaining_scans(self):
        self.login_manager()
        scan = self.create_unrecognized_scan()
        self.create_unrecognized_scan("unrecognized_000002.jpg")

        response = self.client.post(
            reverse("delete_unrecognized_review_scan", args=[self.exam.pk]), {"scan_id": scan.pk},
        )

        self.assertJson(response, 200)
        self.assertEqual(self.unresolved_scans().count(), 1)

    @override_settings(EXAM_PERMISSION_GROUP_NAMES={"manage": ["scan-managers"]})
    def test_amc_import_is_unblocked_after_deletion(self):
        self.login_manager()
        scan = self.create_unrecognized_scan()
        import_url = reverse("import_scans_from_review", args=[self.exam.pk])

        with patch("examc_app.views.amc_views.amc_import_from_review_task.delay", return_value=SimpleNamespace(id="test-job")) as delay:
            self.assertEqual(self.client.post(import_url).status_code, 409)
            delay.assert_not_called()

            self.client.post(reverse("delete_unrecognized_review_scan", args=[self.exam.pk]), {"scan_id": scan.pk})
            self.assertEqual(self.client.post(import_url).status_code, 202)
            delay.assert_called_once_with(self.exam.pk)

    @override_settings(EXAM_PERMISSION_GROUP_NAMES={"manage": ["scan-managers"]})
    def test_assigning_last_scan_leaves_none_unresolved(self):
        self.login_manager()
        scan = self.create_unrecognized_scan()
        self.create_copy_file("0001", "01")

        response = self.client.post(
            reverse("assign_unrecognized_review_scans", args=[self.exam.pk]),
            {"scan_id": scan.pk, "copy_no": "1", "page_no": "2", "assignment_mode": "normal"},
        )

        body = self.assertJson(response, 200)
        self.assertIn("copy 0001, page 02", body["message"])

        scan.refresh_from_db()
        self.assertTrue(scan.resolved)
        self.assertIsNone(scan.deleted_at)

        # Nothing left to assign: the page starts the AMC import once it reloads the table.
        self.assertFalse(self.unresolved_scans().exists())

    @override_settings(EXAM_PERMISSION_GROUP_NAMES={"manage": ["scan-managers"]})
    def test_assigning_selected_scans_in_one_request(self):
        self.login_manager()
        first = self.create_unrecognized_scan("unrecognized_000001.jpg")
        second = self.create_unrecognized_scan("unrecognized_000002.jpg")
        third = self.create_unrecognized_scan("unrecognized_000003.jpg")
        self.create_copy_file("0001", "01")

        # One row per scan, in the table's order; the third one's copy doesn't exist
        response = self.client.post(
            reverse("assign_unrecognized_review_scans", args=[self.exam.pk]),
            {
                "scan_id": [first.pk, second.pk, third.pk],
                "copy_no": ["1", "1", "99"],
                "page_no": ["2", "3", "1"],
                "assignment_mode": ["normal", "normal", "normal"],
            },
        )

        body = self.assertJson(response, 200)
        self.assertEqual(body["message"], "Assigned 2 scans.")
        self.assertEqual(body["assigned"], 2)
        self.assertEqual(body["errors"], ["unrecognized_000003.jpg: Copy 0099 does not exist."])
        self.assertEqual(list(self.unresolved_scans()), [third])
        copy_dir = get_exam_scans_dir(self.exam) / "0001"
        self.assertTrue((copy_dir / "copy_0001_02.jpg").exists())
        self.assertTrue((copy_dir / "copy_0001_03.jpg").exists())

    @override_settings(EXAM_PERMISSION_GROUP_NAMES={"manage": ["scan-managers"]})
    def test_assigning_selected_scans_rejects_rows_that_dont_match(self):
        self.login_manager()
        scan = self.create_unrecognized_scan()

        response = self.client.post(
            reverse("assign_unrecognized_review_scans", args=[self.exam.pk]),
            {"scan_id": [scan.pk], "copy_no": ["1", "2"], "page_no": ["1"], "assignment_mode": ["normal"]},
        )

        self.assertJson(response, 400)
        self.assertTrue(self.unresolved_scans().exists())

    @override_settings(EXAM_PERMISSION_GROUP_NAMES={"manage": ["scan-managers"]})
    def test_delete_view_rejects_other_exam_and_resolved_scan(self):
        self.login_manager()
        scan = self.create_unrecognized_scan()
        other_exam = Exam.objects.create(
            code="OTHER", name="Other exam", semester=self.semester, year=self.year, date=date(2026, 1, 21),
        )
        scan.exam = other_exam
        scan.save(update_fields=["exam"])
        url = reverse("delete_unrecognized_review_scan", args=[self.exam.pk])
        self.assertEqual(self.client.post(url, {"scan_id": scan.pk}).status_code, 404)

        scan.exam = self.exam
        scan.resolved = True
        scan.save(update_fields=["exam", "resolved"])
        self.assertEqual(self.client.post(url, {"scan_id": scan.pk}).status_code, 404)
        self.assertTrue((Path(self.scans_root.name) / scan.relative_path).exists())

    @override_settings(EXAM_PERMISSION_GROUP_NAMES={"manage": ["scan-managers"]})
    def test_delete_view_requires_manage_post_and_csrf(self):
        scan = self.create_unrecognized_scan()
        url = reverse("delete_unrecognized_review_scan", args=[self.exam.pk])
        self.client.force_login(self.user, backend="django.contrib.auth.backends.ModelBackend")
        self.assertEqual(self.client.post(url, {"scan_id": scan.pk}).status_code, 403)

        self.login_manager()
        self.assertEqual(self.client.get(url).status_code, 405)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.user, backend="django.contrib.auth.backends.ModelBackend")
        self.assertEqual(csrf_client.post(url, {"scan_id": scan.pk}).status_code, 403)
        self.assertTrue((Path(self.scans_root.name) / scan.relative_path).exists())
        scan.refresh_from_db()
        self.assertFalse(scan.resolved)

    @override_settings(EXAM_PERMISSION_GROUP_NAMES={"manage": ["scan-managers"]})
    def test_delete_view_reports_file_error_without_starting_amc(self):
        self.login_manager()
        scan = self.create_unrecognized_scan()

        # Parent logger: catches the error whether the view or the review service logs it.
        with (
            patch.object(Path, "unlink", side_effect=PermissionError("Access denied")),
            self.assertLogs("examc_app", level="ERROR"),
        ):
            response = self.client.post(
                reverse("delete_unrecognized_review_scan", args=[self.exam.pk]),
                {"scan_id": scan.pk},
            )

        body = self.assertJson(response, 500)
        self.assertEqual(
            body["error"], "Unable to delete this scan file. Please try again."
        )
        self.assertTrue(self.unresolved_scans().filter(pk=scan.pk).exists())

        scan.refresh_from_db()
        self.assertFalse(scan.resolved)

    @override_settings(EXAM_PERMISSION_GROUP_NAMES={"manage": ["scan-managers"]})
    def test_refreshed_table_contains_separate_delete_form(self):
        self.login_manager()
        self.create_unrecognized_scan()

        response = self.client.get(reverse("unrecognized_review_scans_table", args=[self.exam.pk]))

        self.assertContains(response, reverse("delete_unrecognized_review_scan", args=[self.exam.pk]))
        self.assertContains(response, "js-delete-unrecognized-scan")
        self.assertContains(response, "Delete scan")

    @override_settings(EXAM_PERMISSION_GROUP_NAMES={"manage": ["scan-managers"]})
    def test_bulk_delete_removes_only_selected_scans_and_keeps_audit(self):
        self.login_manager()
        scans = [self.create_unrecognized_scan(f"scan_{index}.jpg") for index in range(3)]
        response = self.client.post(
            reverse("delete_unrecognized_review_scans", args=[self.exam.pk]),
            {"scan_ids": [scans[0].pk, scans[2].pk]},
        )

        body = self.assertJson(response, 200)
        self.assertEqual(body["message"], "Deleted 2 selected scan(s).")
        self.assertEqual(body["errors"], [])

        for index, scan in enumerate(scans):
            scan.refresh_from_db()
            self.assertEqual(scan.resolved, index != 1)
            self.assertEqual((Path(self.scans_root.name) / scan.relative_path).exists(), index == 1)
            if index != 1:
                self.assertEqual(scan.resolved_by, self.user)
                self.assertIsNotNone(scan.deleted_at)

    @override_settings(EXAM_PERMISSION_GROUP_NAMES={"manage": ["scan-managers"]})
    def test_bulk_delete_last_scans_starts_amc_and_deduplicates_selection(self):
        self.login_manager()
        first = self.create_unrecognized_scan()
        second = self.create_unrecognized_scan("second.jpg")

        response = self.client.post(
            reverse("delete_unrecognized_review_scans", args=[self.exam.pk]),
            {"scan_ids": [first.pk, second.pk, first.pk]},
        )

        body = self.assertJson(response, 200)
        # first.pk is sent twice, but deleted once
        self.assertEqual(body["message"], "Deleted 2 selected scan(s).")
        self.assertFalse(self.unresolved_scans().exists())


    @override_settings(EXAM_PERMISSION_GROUP_NAMES={"manage": ["scan-managers"]})
    def test_bulk_delete_rejects_entire_invalid_selection(self):
        self.login_manager()
        scan = self.create_unrecognized_scan()
        resolved_scan = self.create_unrecognized_scan("resolved.jpg")
        resolved_scan.resolved = True
        resolved_scan.save(update_fields=["resolved"])
        foreign_scan = self.create_unrecognized_scan("foreign.jpg")
        foreign_scan.exam = Exam.objects.create(
            code="OTHER", name="Other exam", semester=self.semester, year=self.year, date=date(2026, 1, 21),
        )
        foreign_scan.save(update_fields=["exam"])

        selections = [[], [scan.pk, "invalid"], [scan.pk, 999999], [scan.pk, resolved_scan.pk], [scan.pk, foreign_scan.pk]]
        for selection in selections:
            with self.subTest(selection=selection):
                response = self.client.post(
                    reverse("delete_unrecognized_review_scans", args=[self.exam.pk]), {"scan_ids": selection},
                )

                body = self.assertJson(response, 400)
                self.assertEqual(
                    body["error"],
                    "Select valid unresolved scans for this exam, then try again.",
                )

                scan.refresh_from_db()
                self.assertFalse(scan.resolved)
                for protected_scan in (scan, resolved_scan, foreign_scan):
                    self.assertTrue((Path(self.scans_root.name) / protected_scan.relative_path).exists())

    @override_settings(EXAM_PERMISSION_GROUP_NAMES={"manage": ["scan-managers"]})
    def test_bulk_delete_file_failure_keeps_successful_deletions_and_continues(self):
        self.login_manager()
        scans = [self.create_unrecognized_scan(f"scan_{index}.jpg") for index in range(3)]
        failed_path = Path(self.scans_root.name) / scans[1].relative_path
        original_unlink = Path.unlink

        def unlink(path, *args, **kwargs):
            if path == failed_path:
                raise PermissionError("Access denied")
            return original_unlink(path, *args, **kwargs)

        # Parent logger: catches the error whether the view or the review service logs it.
        with (
            patch.object(Path, "unlink", new=unlink),
            self.assertLogs("examc_app", level="ERROR"),
        ):
            response = self.client.post(
                reverse("delete_unrecognized_review_scans", args=[self.exam.pk]),
                {"scan_ids": [scan.pk for scan in scans]},
            )

        body = self.assertJson(response, 200)
        self.assertEqual(body["message"], "Deleted 2 selected scan(s).")
        self.assertEqual(
            body["errors"], [f"Unable to delete {scans[1].filename}. Please try again."]
        )

        for index, scan in enumerate(scans):
            scan.refresh_from_db()
            self.assertEqual(scan.resolved, index != 1)
            self.assertEqual(scan.deleted_at is None, index == 1)
            self.assertEqual((Path(self.scans_root.name) / scan.relative_path).exists(), index == 1)

    @override_settings(EXAM_PERMISSION_GROUP_NAMES={"manage": ["scan-managers"]})
    def test_bulk_delete_requires_manage_post_and_csrf(self):
        scan = self.create_unrecognized_scan()
        url = reverse("delete_unrecognized_review_scans", args=[self.exam.pk])
        self.client.force_login(self.user, backend="django.contrib.auth.backends.ModelBackend")
        self.assertEqual(self.client.post(url, {"scan_ids": [scan.pk]}).status_code, 403)

        self.login_manager()
        self.assertEqual(self.client.get(url).status_code, 405)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.user, backend="django.contrib.auth.backends.ModelBackend")
        self.assertEqual(csrf_client.post(url, {"scan_ids": [scan.pk]}).status_code, 403)
        self.assertTrue((Path(self.scans_root.name) / scan.relative_path).exists())
        scan.refresh_from_db()
        self.assertFalse(scan.resolved)

    @override_settings(EXAM_PERMISSION_GROUP_NAMES={"manage": ["scan-managers"]})
    def test_refreshed_table_contains_bulk_form_and_associated_checkboxes(self):
        self.login_manager()
        for index in range(2):
            self.create_unrecognized_scan(f"scan_{index}.jpg")

        response = self.client.get(reverse("unrecognized_review_scans_table", args=[self.exam.pk]))

        self.assertContains(response, reverse("delete_unrecognized_review_scans", args=[self.exam.pk]))
        self.assertContains(response, 'form="deleteSelectedUnrecognizedScansForm"', count=2)
        self.assertContains(response, 'name="scan_ids"', count=2)
        self.assertContains(response, "js-select-all-unrecognized-scans", count=1)