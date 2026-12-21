import json
import shutil
import tempfile
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

import reportlab
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from PIL import Image

from examc_app.forms import misc as forms_misc
from examc_app.utils import rooms_plans_functions as functions
from examc_app.views import rooms_plans_views as views

# A font that comes with ReportLab, so the test needs no font from the server's media
TEST_FONT = Path(reportlab.__file__).parent / "fonts" / "VeraBd.ttf"


class RoomPlanPreviewsTest(TestCase):
    """room_plan_previews: the Automatic tab's plans, redrawn as the settings change."""

    def setUp(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        folders = {name: root / name for name in ("map", "csv", "export")}
        for folder in folders.values():
            folder.mkdir()

        # Two rooms: A with 10 seats, B with 5
        for name, seats in (("A", 10), ("B", 5)):
            Image.new("RGB", (400, 200), "white").save(folders["map"] / f"{name}.jpg")
            rows = "\n".join(f"{20 + 30 * index},{50}" for index in range(seats))
            (folders["csv"] / f"{name}.csv").write_text(f"x,y\n{rows}\n")
        self.export_dir = folders["export"]

        stack = ExitStack()
        self.addCleanup(stack.close)
        for module, names in (
            (forms_misc, {"CSV_DIR": "csv", "MAP_DIR": "map"}),
            (views, {"CSV_DIR": "csv", "EXPORT_DIR": "export"}),
            (functions, {"CSV_DIR": "csv", "MAP_DIR": "map", "EXPORT_DIR": "export"}),
        ):
            for constant, folder in names.items():
                stack.enter_context(mock.patch.object(module, constant, folders[folder]))
        stack.enter_context(mock.patch.object(functions, "FONT_PATH", TEST_FONT))

    def post(self, rooms: list[str], **fields: object):
        data = {
            "csv_file": ["A.csv", "B.csv"],
            "room_order": json.dumps(["A.csv", "B.csv"]),
            "numbering_option": "continuous",
            "room_filling": "fill",
            "shape_to_draw": "circle",
            "pdf_output": "single",
            "preview_rooms": json.dumps(rooms),
            **fields,
        }
        return self.client.post(reverse("room_plan_previews"), data)

    def test_draws_only_the_rooms_asked_for(self):
        response = self.post(["B.csv"], room_filling="spread", last_seat_number=6)

        self.assertEqual(response.status_code, 200)
        result = response.json()
        # The ranges of every room (they depend on each other), the plan of B only
        self.assertEqual(result["ranges"], {"A.csv": [1, 4], "B.csv": [5, 6]})
        self.assertEqual(list(result["plans"]), ["B.csv"])
        self.assertIn("/rooms_plans/export/B_", result["plans"]["B.csv"])
        self.assertIn("?v=", result["plans"]["B.csv"])
        self.assertEqual([path.name.split("_")[0] for path in self.export_dir.glob("*.jpg")], ["B"])

    def test_room_without_numbers_has_no_plan(self):
        # In order: the 8 numbers fit in A, B gets none
        result = self.post(["A.csv", "B.csv"], last_seat_number=8).json()

        self.assertEqual(result["ranges"], {"A.csv": [1, 8], "B.csv": [9, 8]})
        self.assertEqual(list(result["plans"]), ["A.csv"])

    def test_impossible_settings_give_the_message(self):
        response = self.post(["A.csv"], last_seat_number=100)

        self.assertEqual(response.status_code, 400)
        self.assertIn("don't fit in the 15 seats", response.json()["error"])

    def test_form_errors_give_the_message(self):
        response = self.post(["A.csv"], csv_file=[], room_order="[]")

        self.assertEqual(response.status_code, 400)
        self.assertIn("Rooms", response.json()["error"])

    def test_special_ids_are_seats_across_the_rooms(self):
        # A has seats 1-10, B 11-15; rows in any order, seat 3 without a row
        special = SimpleUploadedFile("ids.csv", b"id;label;color\n12;B-2;red\n1;A-1;\n2;A-2;#00f\n", "text/csv")
        result = self.post(["A.csv", "B.csv"], numbering_option="special", special_file=special).json()

        self.assertEqual(result["ranges"], {"A.csv": [1, 10], "B.csv": [11, 15]})
        self.assertEqual(sorted(result["plans"]), ["A.csv", "B.csv"])

    def test_special_ids_past_the_last_seat(self):
        special = SimpleUploadedFile("ids.csv", b"id,label\n1,a\n16,b\n20,c\n", "text/csv")
        response = self.post(["A.csv"], numbering_option="special", special_file=special)

        self.assertEqual(response.status_code, 400)
        self.assertIn("have 15 seats, but the special numbering file has labels for seats 16, 20", response.json()["error"])

    def test_special_file_is_not_kept(self):
        special = SimpleUploadedFile("ids.csv", b"id,label\n1,100001\n", "text/csv")
        self.assertEqual(self.post(["A.csv"], numbering_option="special", special_file=special).status_code, 200)

        # The next request without the file: nothing was kept on the server
        response = self.post(["A.csv"], numbering_option="special")
        self.assertEqual(response.status_code, 400)
        self.assertIn("needs a special numbering CSV file", response.json()["error"])
        self.assertNotIn("special_file_path", self.client.session)

    def test_special_numbering_without_a_file(self):
        response = self.post(["A.csv"], numbering_option="special")

        self.assertEqual(response.status_code, 400)
        self.assertIn("needs a special numbering CSV file", response.json()["error"])


class ReadSpecialFileTest(TestCase):
    """read_special_file: labels by seat id; the order of the rows doesn't matter."""

    def test_labels_by_seat_id(self):
        text = "id;label;color\n5;105;Blue\n1;101;\n\n2;;\n3;103;yellow\n"
        entries = functions.read_special_file(text, "ids.csv")

        # The empty line and the row without a label are ignored: seats 2 and 4 stay empty
        self.assertEqual(sorted(entries), [1, 3, 5])
        self.assertEqual(entries[5], functions.SpecialEntry("105", (0, 0, 255)))
        self.assertEqual(entries[3].color, (255, 255, 0))
        self.assertIsNone(entries[1].color)

    def test_columns_in_any_order_or_no_header(self):
        for text in ("label,ID,Color\nx,7,red\n", "id,label,color\n7,x,red\n", "7,x,red\n"):
            with self.subTest(text=text):
                self.assertEqual(functions.read_special_file(text, "f.csv"), {7: functions.SpecialEntry("x", (255, 0, 0))})

    def test_wrong_rows(self):
        for text, message in (
            ("label,color\nx,red\n", "expected the columns"),
            ("id,label\nA1,x\n", "row 2: the id must be a seat number"),
            ("id,label\n0,x\n", "row 2: the id must be a seat number"),
            ("id,label\n4,x\n4,y\n", "row 3: seat 4 is already on row 2"),
            ("id,label,color\n1,x,\n2,y,notacolor\n", "row 3: unknown color"),
        ):
            with self.subTest(text=text), self.assertRaisesMessage(functions.RoomPlanError, message):
                functions.read_special_file(text, "f.csv")

    def test_excel_encoding(self):
        text = functions.decode_csv("id;label\n1;A-é\n".encode("cp1252"), "f.csv")
        self.assertEqual(functions.read_special_file(text, "f.csv")[1].label, "A-é")
