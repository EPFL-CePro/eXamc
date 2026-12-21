import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from django import forms
from django.conf import settings
from django.core.validators import FileExtensionValidator
from django.http import QueryDict

from examc_app.forms.general import (
    ExamcSelectMultiple,
    FileInputWidget,
    InlineRadioSelect,
)

ROOMS_PLANS_ROOT = Path(settings.ROOMS_PLANS_ROOT)
CSV_DIR = ROOMS_PLANS_ROOT / "csv"
MAP_DIR = ROOMS_PLANS_ROOT / "map"

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp")


def room_label(file_name: str) -> str:
    """A room as people write it: "CO_1.csv" -> "CO 1"."""
    return Path(file_name).stem.replace("_", " ")


# Choices are callables so new room files show up without restarting the server.

def csv_choices() -> list[tuple[str, str]]:
    return sorted((path.name, room_label(path.name)) for path in CSV_DIR.glob("*.csv"))


def image_choices() -> list[tuple[str, str]]:
    return sorted(
        (path.name, room_label(path.name))
        for path in MAP_DIR.iterdir()
        if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS
    )


def find_room_csv(room: str) -> str | None:
    """A room's seat list: "CO_1", "CO_1.csv" and "CO_1.jpg" all give "CO_1.csv" (None if there is none)."""
    stem = Path(room).stem.lower()
    return next((path.name for path in CSV_DIR.glob("*.csv") if path.stem.lower() == stem), None)


def find_room_image(room: str) -> Path | None:
    """A room's plan image, looked up by room name with or without extension (None if there is none)."""
    stem = Path(room).stem.lower()
    return next(
        (
            path
            for path in MAP_DIR.iterdir()
            if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS and path.stem.lower() == stem
        ),
        None,
    )


def rooms_from_query(query: QueryDict, key: str, choices: Iterable[tuple[str, str]]) -> list[str]:
    """
    The rooms in the URL (?rooms=CO_1,CM_1106: room names without extension, separated by commas;
    repeating the parameter works too), as the values of the form's room choices ("CO_1.csv"), in
    their order in the URL. Unknown rooms and repeats are left out.
    """
    by_name = {Path(value).stem.lower(): value for value, _ in choices}
    rooms: list[str] = []
    for value in query.getlist(key):
        for room in value.split(","):
            choice = by_name.get(room.strip().lower())
            if choice and choice not in rooms:
                rooms.append(choice)
    return rooms


def order_rooms(rooms: list[str], raw_order: str) -> list[str]:
    """
    Put `rooms` in the order of `raw_order` (a JSON list of the same values, as the plans are shown).

    The order only sorts: it can't add or drop a room. Rooms missing from it keep their
    relative order at the end, and an unreadable order leaves `rooms` as they are.
    """
    try:
        order = json.loads(raw_order) if raw_order else []
    except json.JSONDecodeError:
        order = []
    if not isinstance(order, list):
        order = []

    rank: dict[str, int] = {}
    for index, room in enumerate(order):
        if isinstance(room, str):
            rank.setdefault(room, index)

    # sorted() is stable: unranked rooms keep the order they came in
    return sorted(rooms, key=lambda room: rank.get(room, len(order)))


def room_select(**attrs: str | int) -> ExamcSelectMultiple:
    """Multiple room picker (<examc-select>, its value an array); data-room-select is what the TypeScript looks for."""
    return ExamcSelectMultiple(
        attrs={"data-room-select": "", **attrs},
        placeholder="Search a room...",
        empty_text="No room found",
        # "co1", "CO 1", "co-1" all find CO_1
        ignore_separators=True,
    )


def shape_field() -> forms.ChoiceField:
    """The shape drawn around each number (both tabs)."""
    return forms.ChoiceField(
        choices=[("circle", "Circle"), ("square", "Square")],
        label="Shape",
        widget=InlineRadioSelect,
        initial="circle",
    )


def pdf_output_field() -> forms.ChoiceField:
    """One PDF for all the rooms, or one per room (both tabs). Values match PDF_SINGLE / PDF_PER_ROOM."""
    return forms.ChoiceField(
        choices=[("single", "One PDF"), ("per_room", "One PDF per room")],
        label="Download as",
        widget=InlineRadioSelect(option_tooltips={
            "single": "All the rooms in one PDF, a page each.",
            "per_room": "A ZIP with a PDF for each room.",
        }),
        initial="single",
    )


ROOM_HELP = "Seats are numbered in plan order. Drag the plans on the right to change it."


class SeatingForm(forms.Form):
    csv_file = forms.MultipleChoiceField(
        choices=csv_choices,
        label="Rooms",
        help_text=ROOM_HELP,
        widget=room_select(),
    )

    # The plans' order on the page, as a JSON list of csv_file values (filled in by the TypeScript).
    # Kept by the bound form, so the order survives a re-render after a POST.
    room_order = forms.CharField(
        required=False,
        widget=forms.HiddenInput(attrs={"data-room-order": ""}),
    )

    numbering_option = forms.ChoiceField(
        choices=[("continuous", "Continuous"), ("special", "From a file")],
        label="Numbering",
        widget=InlineRadioSelect(option_tooltips={
            "continuous": "1, 2, 3... from the first seat number.",
            "special": "The ids of your CSV file, e.g. for students with special needs.",
        }),
        initial="continuous",
    )

    # Right under the numbering: it's the file of "From a file" (shown only with that option)
    special_file = forms.FileField(
        label="CSV file",
        required=False,
        help_text="Columns: id (seat number, counted across the rooms in order), label, and optionally color "
                  "(a name, #hex or rgb()). Seats without a row stay empty.",
        widget=forms.FileInput(attrs={"class": "form-control", "accept": ".csv,text/csv"}),
    )

    # Values match ROOM_FILLING_SPREAD / ROOM_FILLING_IN_ORDER of seat_ranges()
    room_filling = forms.ChoiceField(
        choices=[("fill", "Fill rooms in order"), ("spread", "Fill rooms evenly")],
        label="Room filling",
        widget=InlineRadioSelect(
            option_tooltips={
                "spread": "Each room gets the same share of its seats filled. E.g. 120 students, rooms of 100 and 50: 80 + 40.",
                "fill": "Each room is full before the next one starts. E.g. 120 students, rooms of 100 and 50: 100 + 20.",
            }
        ),
        initial="fill",
    )

    # Shown side by side on one "Seats" row (_form_fields.html), each with its help text under it.
    # The page shows what an empty field means in gray: 1, and the last seat of the rooms.
    first_seat_number = forms.IntegerField(
        label="First seat",
        help_text="Empty: starts at 1.",
        required=False,
        widget=forms.NumberInput(attrs={"class": "form-control", "placeholder": "1", "aria-label": "First seat"}),
    )

    last_seat_number = forms.IntegerField(
        label="Last seat",
        help_text="Empty: all available seats.",
        required=False,
        widget=forms.NumberInput(attrs={"class": "form-control", "aria-label": "Last seat"}),
    )

    shape_to_draw = shape_field()
    pdf_output = pdf_output_field()

    def clean(self) -> dict[str, Any]:
        super().clean()
        # The stubs type clean()'s result as possibly None; cleaned_data is always the dict it returns
        cleaned = self.cleaned_data
        rooms: list[str] | None = cleaned.get("csv_file")
        if rooms:
            # From here on csv_file is in the order of the plans on the page
            cleaned["csv_file"] = order_rooms(rooms, cleaned.get("room_order") or "")
        return cleaned


class SeatingSpecialForm(forms.Form):
    img_file = forms.MultipleChoiceField(
        choices=image_choices,
        label="Rooms",
        help_text=ROOM_HELP,
        widget=room_select(),
    )

    numbering_option = forms.ChoiceField(
        choices=[("numbers", "Numbers"), ("letters", "Letters"), ("prefix", "Prefix")],
        label="Numbering",
        widget=InlineRadioSelect(option_tooltips={
            "numbers": "1, 2, 3...",
            "letters": "A, B... Z, then AA, AB...",
            "prefix": "Your text before each number, e.g. A-13.",
        }),
        initial="numbers",
    )

    shape_to_draw = shape_field()
    pdf_output = pdf_output_field()


class PeopleSearchForm(forms.Form):
    file = forms.FileField(
        label="Excel file (.xlsx)",
        validators=[FileExtensionValidator(allowed_extensions=["xlsx"])],
        widget=FileInputWidget(accept=[".xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"])
    )