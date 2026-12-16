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

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png")


# Choices are callables so new room files show up without restarting the server.

def csv_choices() -> list[tuple[str, str]]:
    return sorted((path.name, path.stem) for path in CSV_DIR.glob("*.csv"))


def image_choices() -> list[tuple[str, str]]:
    return sorted(
        (path.name, path.stem)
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
    )


def shape_field() -> forms.ChoiceField:
    """The shape drawn around each number (both tabs)."""
    return forms.ChoiceField(
        choices=[("circle", "Circle"), ("square", "Square")],
        label="Shape to draw",
        help_text="Choose the shape drawn around each number.",
        widget=InlineRadioSelect,
        initial="circle",
    )


def pdf_output_field() -> forms.ChoiceField:
    """One PDF for all the rooms, or one per room (both tabs). Values match PDF_SINGLE / PDF_PER_ROOM."""
    return forms.ChoiceField(
        choices=[("single", "One PDF"), ("per_room", "One PDF per room")],
        label="Download",
        help_text="Choose how the seat maps are downloaded.",
        widget=InlineRadioSelect(option_tooltips={
            "single": "A single PDF with one page per room, in the order of the plans.",
            "per_room": "A ZIP with a PDF for each room, numbered in the order of the plans "
                        "(just the PDF when there is one room).",
        }),
        initial="single",
    )


ROOM_HELP = (
    "Select one or more rooms. Seats are numbered in the order the plans are shown: "
    "drag a plan, or use its arrows, to move it."
)


class SeatingForm(forms.Form):
    csv_file = forms.MultipleChoiceField(
        choices=csv_choices,
        label="Room",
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
        choices=[("continuous", "Continuous"), ("special", "Special")],
        label="Numbering option",
        help_text="Select how seats are numbered.",
        widget=InlineRadioSelect(option_tooltips={
            "continuous": "Seats are numbered one after the other, from the first seat number.",
            "special": "For student needs: the numbers are the ones in the special .csv file. Upload it, "
                       "fill in the first and last number, then download.",
        }),
        initial="continuous",
    )

    skipping_option = forms.ChoiceField(
        choices=[("noskip", "No skip"), ("skip", "Skip")],
        label="Skip option",
        help_text="Choose whether to skip seats.",
        widget=InlineRadioSelect(option_tooltips={
            "noskip": "Every seat gets a number.",
            "skip": "The seats whose numbers are in the uploaded .csv file are left empty.",
        }),
        initial="noskip",
    )

    fill_all_seats = forms.BooleanField(
        required=False,
        label="Fill all seats",
        help_text="Fill all seats of the plans from the first number to the end of the plan.",
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )

    # Values match ROOM_FILLING_SPREAD / ROOM_FILLING_IN_ORDER of seat_ranges()
    room_filling = forms.ChoiceField(
        choices=[("spread", "Spread across rooms"), ("fill", "Fill rooms in order")],
        label="Room filling",
        help_text="Choose how the seat numbers are shared between the selected rooms.",
        widget=InlineRadioSelect(option_tooltips={
            "spread": "The seat numbers are shared out across all the selected rooms.",
            "fill": "Each room is filled completely before the next one, in the order of the plans. "
                    "Rooms left over get no seat map.",
        }),
        initial="spread",
    )

    first_seat_number = forms.IntegerField(
        label="First seat number",
        help_text="Enter the starting seat number. Empty means 1.",
        required=False,
        initial=1,
        widget=forms.NumberInput(attrs={"class": "form-control"}),
    )

    last_seat_number = forms.IntegerField(
        label="Last seat number",
        help_text="Enter the last seat number.",
        required=False,
        widget=forms.NumberInput(attrs={"class": "form-control"}),
    )

    special_file = forms.FileField(
        label="Special file",
        required=False,
        help_text="A CSV file with all the numbers you want to skip or add.",
        widget=forms.FileInput(attrs={"class": "form-control", "accept": ".csv,text/csv"}),
    )

    shape_to_draw = shape_field()
    pdf_output = pdf_output_field()

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean()
        rooms: list[str] | None = cleaned.get("csv_file")
        if rooms:
            # From here on csv_file is in the order of the plans on the page
            cleaned["csv_file"] = order_rooms(rooms, cleaned.get("room_order") or "")
        return cleaned


class SeatingSpecialForm(forms.Form):
    img_file = forms.MultipleChoiceField(
        choices=image_choices,
        label="Room",
        help_text=ROOM_HELP,
        widget=room_select(),
    )

    numbering_option = forms.ChoiceField(
        choices=[("numbers", "Numbers"), ("letters", "Letters"), ("prefix", "Prefix")],
        label="Numbering option",
        help_text="Select how seats are numbered.",
        widget=InlineRadioSelect(option_tooltips={
            "numbers": "1, 2, 3, ...",
            "letters": "A, B, ..., Z, then AA, AB, ...",
            "prefix": "Your text before each number, e.g. MyPrefix-13.",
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