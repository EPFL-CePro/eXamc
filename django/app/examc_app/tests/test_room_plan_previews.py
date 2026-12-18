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

    def test_special_file_rows_are_seats(self):
        # 3 rows, the 2nd without a label (a seat left empty), then a trailing row without one (ignored)
        special = SimpleUploadedFile("ids.csv", b"label;color\n100001;red\n;\n100003;#00f\n;\n", "text/csv")
        result = self.post(["A.csv"], numbering_option="special", special_file=special).json()

        self.assertEqual(result["special_count"], 3)
        self.assertEqual(result["ranges"], {"A.csv": [1, 3], "B.csv": [4, 3]})

    def test_special_file_is_not_kept(self):
        special = SimpleUploadedFile("ids.csv", b"label\n100001\n", "text/csv")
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
    """read_special_file: row N after the header is for seat N; a row without a label leaves it empty."""

    def test_rows_without_a_label_leave_their_seat_empty(self):
        # Like a real file: 96 labels, 8 seats left empty (97 to 104), 6 labels, then rows without one
        lines = ["id;color", *(f"{n};" for n in range(1, 97)), *([";"] * 8),
                 "101;", "102;Yellow", *(f"{n};" for n in range(103, 107)), *([";"] * 50)]
        entries = functions.read_special_file("\n".join(lines), "ids.csv")

        self.assertEqual(len(entries), 110)  # the trailing rows without a label don't count
        self.assertEqual(entries[95].label, "96")
        self.assertEqual([entry.label for entry in entries[96:104]], [""] * 8)  # seats 97 to 104
        self.assertEqual(entries[104].label, "101")  # seat 105
        self.assertEqual(entries[105].color, (255, 255, 0))

    def test_label_and_id_columns(self):
        for header in ("label,color", "color,label", "ID,Color"):
            with self.subTest(header=header):
                row = "7,red" if header.lower().startswith(("label", "id")) else "red,7"
                entries = functions.read_special_file(f"{header}\n{row}\n", "f.csv")
                self.assertEqual(entries, [functions.SpecialEntry("7", (255, 0, 0))])

    def test_unknown_color_is_an_error(self):
        with self.assertRaisesMessage(functions.RoomPlanError, "row 3: unknown color"):
            functions.read_special_file("label,color\n1,\n2,notacolor\n", "f.csv")

    def test_excel_encoding(self):
        text = functions.decode_csv("label\nA-é\n".encode("cp1252"), "f.csv")
        self.assertEqual(functions.read_special_file(text, "f.csv")[0].label, "A-é")
