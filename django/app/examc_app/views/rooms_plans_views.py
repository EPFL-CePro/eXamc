import csv
import json
import logging
import math
import secrets
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.files.uploadedfile import UploadedFile
from django.http import (
    FileResponse,
    Http404,
    HttpRequest,
    HttpResponse,
    HttpResponseBadRequest,
    JsonResponse,
)
from django.http.response import HttpResponseBase
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_POST
from django.views.generic.edit import FormView

from examc_app.forms.misc import (
    SeatingForm,
    SeatingSpecialForm,
    csv_choices,
    find_room_csv,
    find_room_image,
    image_choices,
    rooms_from_query,
)
from examc_app.utils.rooms_plans_functions import (
    SPECIAL_COLOR_COLUMN,
    SPECIAL_LABEL_COLUMN,
    ManualRoom,
    RoomPlan,
    RoomPlanError,
    SpecialEntry,
    count_seats,
    decode_csv,
    generate_manual_plans,
    generate_plans,
    read_special_file,
)
from examc_app.utils.url_settings import (
    initial_from_query,
    url_defaults,
)
from examc_app.utils.view_context_helpers import ViewContext

logger = logging.getLogger(__name__)

ROOMS_PLANS_ROOT = Path(settings.ROOMS_PLANS_ROOT)
CSV_DIR = ROOMS_PLANS_ROOT / "csv"
EXPORT_DIR = ROOMS_PLANS_ROOT / "export"

# Values of the forms' pdf_output
PDF_SINGLE = "single"
PDF_PER_ROOM = "per_room"

# Limits of a Manual tab request
MAX_MANUAL_ROOMS = 200
MAX_LABELS_PER_ROOM = 2000
MAX_LABEL_LENGTH = 30

ROOM_FILLING_SPREAD = "spread"
ROOM_FILLING_IN_ORDER = "fill"

# The sample special file offered for download (special_file_sample): one row per seat, and a row
# without a label for a seat left empty
SPECIAL_SAMPLE_ROWS = [
    ("100001", ""),
    ("100002", "red"),
    ("", ""),
    ("100003", "#1e90ff"),
    ("100004", "rgb(0, 128, 0)"),
    ("100005", "yellow"),
]


SeatRange = tuple[int, int]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def calculate_seat_numbers(
    seat_counts: list[int],
    first_seat_number: int,
    last_seat_number: int,
) -> tuple[list[int], list[int]]:
    """
    Split [first_seat_number, last_seat_number] across rooms in proportion to their size.
    Returns (first numbers, last numbers), one per room. Raises ValueError if impossible.

    Each room gets its share rounded down, then the numbers left over go one by one to the rooms
    with the largest remainders, so the shares always add up exactly. A room whose share rounds to
    nothing gets an empty range (last = first - 1), like with fill_rooms_in_order(). More numbers
    than seats: every room is full, and the numbers past the last seat aren't placed.
    """
    total_seats = sum(seat_counts)
    if total_seats == 0:
        raise ValueError("The selected rooms have no seats")
    if last_seat_number < first_seat_number:
        raise ValueError("The last seat number can't be smaller than the first seat number.")

    numbers = min(last_seat_number - first_seat_number + 1, total_seats)
    shares = [count * numbers / total_seats for count in seat_counts]
    sizes = [math.floor(share) for share in shares]

    # floor(share) + 1 never exceeds the room's seats: a share equal to them has no remainder
    by_remainder = sorted(range(len(shares)), key=lambda index: shares[index] - sizes[index], reverse=True)
    for index in by_remainder[: numbers - sum(sizes)]:
        sizes[index] += 1

    firsts: list[int] = []
    lasts: list[int] = []
    next_first = first_seat_number
    for size in sizes:
        firsts.append(next_first)
        lasts.append(next_first + size - 1)
        next_first += size

    return firsts, lasts


def fill_rooms_in_order(seat_counts: list[int], first_seat_number: int, last_seat_number: int) -> tuple[list[int], list[int]]:
    """
    Fill each room completely before the next one, in the given order.

    Returns the first and last numbers of each room, like calculate_seat_numbers(). A room left
    over once all the numbers are placed gets an empty range (last = first - 1).
    Raises ValueError if the numbers don't fit in the rooms.
    """
    if last_seat_number < first_seat_number:
        raise ValueError("The last seat number can't be smaller than the first seat number.")

    needed = last_seat_number - first_seat_number + 1
    available = sum(seat_counts)
    if needed > available:
        raise ValueError(
            f"{needed} seat numbers don't fit in the {available} seats of the selected rooms. "
            "Select more rooms or lower the last seat number."
        )

    firsts: list[int] = []
    lasts: list[int] = []
    current = first_seat_number
    for count in seat_counts:
        # Once the last number is placed, current = last + 1 and min() gives last: an empty range
        room_last = min(current + count - 1, last_seat_number)
        firsts.append(current)
        lasts.append(room_last)
        current = room_last + 1

    return firsts, lasts


def seat_ranges(
    seat_counts: list[int],
    *,
    numbering_option: str,
    first_seat_number: int,
    last_seat_number: int | None,
    special_count: int | None,
    room_filling: str = ROOM_FILLING_SPREAD,
) -> list[SeatRange]:
    """
    First and last seat number for each room. Raises ValueError if impossible.

    room_filling decides how the numbers are shared between the rooms: "spread" across them, or
    "fill" them one after the other, in order, leaving the remaining rooms with an empty range
    (last < first). No last number numbers every seat from the first number.

    Special numbering places every row of the special file (special_count of them, rows without a label
    included: they leave their seat empty): the ranges are then positions in the file (1 to
    special_count). First and last seat number don't apply.
    """
    share = fill_rooms_in_order if room_filling == ROOM_FILLING_IN_ORDER else calculate_seat_numbers

    if numbering_option == "special":
        if special_count is None:
            raise ValueError("Special numbering needs a special numbering CSV file. Upload one and try again.")
        if special_count == 0:
            raise ValueError("The special numbering file has no labels.")
        available = sum(seat_counts)
        if special_count > available:
            raise ValueError(
                f"The {special_count} rows of the special numbering file don't fit in the {available} seats "
                "of the selected rooms. Select more rooms."
            )
        firsts, lasts = share(seat_counts, 1, special_count)
    else:
        # Every seat of every room: both ways of sharing then fill each room completely
        if last_seat_number is None:
            last_seat_number = first_seat_number + sum(seat_counts) - 1
        firsts, lasts = share(seat_counts, first_seat_number, last_seat_number)

    return list(zip(firsts, lasts))



def get_user_token(request: HttpRequest) -> str:
    token: str | None = request.session.get("user_token")
    if token is None:
        token = secrets.token_hex(16)
        request.session["user_token"] = token
    return token


def remove_files(directory: Path, pattern: str) -> None:
    for path in directory.glob(pattern):
        if path.is_file():
            path.unlink(missing_ok=True)


def export_file_name(image_file: str, token: str) -> str:
    return f"{Path(image_file).stem}_{token}_export.jpg"


def pdf_download(pdf_paths: list[Path], room_names: list[str], *, per_room: bool, zip_path: Path) -> FileResponse:
    """
    The PDFs as a download: the single PDF, the room's PDF when there is one room, or a ZIP with
    one PDF per room, numbered so the files list in the order of the plans.
    """
    if len(pdf_paths) == 1:
        name = f"{room_names[0]}.pdf" if per_room else "seat_maps.pdf"
        return FileResponse(pdf_paths[0].open("rb"), as_attachment=True, filename=name,
                            content_type="application/pdf")

    with zipfile.ZipFile(zip_path, "w") as archive:
        for index, (name, pdf_path) in enumerate(zip(room_names, pdf_paths), start=1):
            archive.write(pdf_path, f"{index:02d}_{name}.pdf")
    return FileResponse(zip_path.open("rb"), as_attachment=True, filename="seat_maps.zip")


def parse_manual_request(payload: Any, token: str) -> tuple[list[ManualRoom], str, str]:
    """
    A Manual tab request, as sent by plan-export.ts:

        {"rooms": [{"room": "CO_1", "labels": [{"x": 12.5, "y": 40.1, "text": "1"}, ...]}, ...],
         "shape": "circle", "pdf_output": "single"}

    x and y are in % of the plan image. Returns (rooms, shape, pdf_output).
    Raises ValueError with a message for the user.
    """
    if not isinstance(payload, dict):
        raise ValueError("Invalid request.")

    shapes = {value for value, _ in SeatingSpecialForm.base_fields["shape_to_draw"].choices}
    shape = payload.get("shape", "circle")
    if shape not in shapes:
        raise ValueError(f"Unknown shape: {shape}")

    pdf_output = payload.get("pdf_output", PDF_SINGLE)
    if pdf_output not in (PDF_SINGLE, PDF_PER_ROOM):
        raise ValueError(f"Unknown download option: {pdf_output}")

    rooms_data = payload.get("rooms")
    if not isinstance(rooms_data, list) or not rooms_data:
        raise ValueError("Select at least one room.")
    if len(rooms_data) > MAX_MANUAL_ROOMS:
        raise ValueError(f"At most {MAX_MANUAL_ROOMS} rooms at a time.")

    rooms: list[ManualRoom] = []
    for room_data in rooms_data:
        if not isinstance(room_data, dict):
            raise ValueError("Invalid request.")
        name = str(room_data.get("room", ""))
        image = find_room_image(name)
        if image is None:
            raise ValueError(f"No plan image found for: {name}")

        labels_data = room_data.get("labels", [])
        if not isinstance(labels_data, list) or len(labels_data) > MAX_LABELS_PER_ROOM:
            raise ValueError(f"{name}: at most {MAX_LABELS_PER_ROOM} labels per room.")

        labels: list[tuple[float, float, str]] = []
        for label in labels_data:
            try:
                x, y = float(label["x"]), float(label["y"])
                text = str(label["text"])[:MAX_LABEL_LENGTH]
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError(f"{name}: invalid label.") from error
            if not (0 <= x <= 100 and 0 <= y <= 100):  # also refuses NaN and infinities
                raise ValueError(f"{name}: a label is outside the plan.")
            labels.append((x, y, text))

        # Files of the Manual tab end in _manual, so they don't replace the Automatic tab's previews
        rooms.append(ManualRoom(image.name, f"{image.stem}_{token}_manual.jpg", labels))

    return rooms, shape, pdf_output


class PlanRequestError(Exception):
    """The settings can't give seat maps; the message is meant for the user."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class PlanRequest:
    """What the Automatic tab's settings give: the seat range of every room, ready to draw."""

    csv_files: list[str]     # every selected room, in the order of the plans
    ranges: list[SeatRange]  # one per csv_files; empty (last < first) for a room left without numbers
    rooms: list[RoomPlan]    # the rooms with numbers, in order: what generate_plans() draws
    numbering_option: str
    special_entries: list[SpecialEntry] | None  # special numbering: the file's rows, one per seat
    shape: str


def special_entries_from(uploaded: UploadedFile | None) -> list[SpecialEntry]:
    """
    The rows of the uploaded special file, read in memory: it isn't kept on the server, so every
    request sends it. Raises PlanRequestError with a message for the user.
    """
    if uploaded is None:
        raise PlanRequestError("Special numbering needs a special numbering CSV file. Choose one and try again.")
    name = Path(uploaded.name or "special.csv").name
    try:
        return read_special_file(decode_csv(uploaded.read(), name), name)
    except RoomPlanError as error:
        raise PlanRequestError(f"Error reading the special numbering file: {error}") from error


def plan_request(data: dict[str, Any], token: str) -> PlanRequest:
    """
    The seat range of every room from the Automatic tab's cleaned data (SeatingForm).
    Raises PlanRequestError with a message for the user.
    """
    # Already in the order of the plans on the page (SeatingForm.clean)
    csv_files: list[str] = data["csv_file"]
    numbering_option: str = data["numbering_option"]

    # Empty "first seat number" means start at 1
    first_seat_number: int = data["first_seat_number"] if data["first_seat_number"] is not None else 1

    # Room images: the image in map/ with the same name as the CSV (CO_1.csv -> CO_1.jpg),
    # so new or renamed plans work without a code change
    image_paths = [find_room_image(csv_file) for csv_file in csv_files]
    missing = [csv_file for csv_file, path in zip(csv_files, image_paths) if path is None]
    if missing:
        raise PlanRequestError(f"No plan image found for: {', '.join(missing)}", status=404)
    image_files = [path.name for path in image_paths if path is not None]

    # Seats per room (each CSV is read once)
    seat_counts: list[int] = []
    for csv_file in csv_files:
        count = count_seats(CSV_DIR / csv_file)
        if count is None:
            raise PlanRequestError(f"Error reading CSV file: {csv_file}", status=500)
        seat_counts.append(count)

    # Its rows are shared out between the rooms (seat_ranges), so they're read here
    special_entries = special_entries_from(data["special_file"]) if numbering_option == "special" else None

    try:
        ranges = seat_ranges(
            seat_counts,
            numbering_option=numbering_option,
            first_seat_number=first_seat_number,
            last_seat_number=data["last_seat_number"],
            special_count=len(special_entries) if special_entries is not None else None,
            room_filling=data["room_filling"],
        )
    except ValueError as error:
        raise PlanRequestError(str(error)) from error

    rooms = [
        RoomPlan(
            image_file=image_file,
            csv_file=csv_file,
            export_file=export_file_name(image_file, token),
            first_seat=first,
            last_seat=last,
        )
        for image_file, csv_file, (first, last) in zip(image_files, csv_files, ranges)
        # Rooms left without numbers (fewer numbers than rooms, or "Fill rooms in order") get no seat map
        if last >= first
    ]

    return PlanRequest(
        csv_files=csv_files,
        ranges=ranges,
        rooms=rooms,
        numbering_option=numbering_option,
        special_entries=special_entries,
        shape=data["shape_to_draw"],
    )


def form_errors_text(form: SeatingForm) -> str:
    """The form's errors as one line, each after its field's label."""
    messages: list[str] = []
    for name, errors in form.errors.items():
        field = form.fields.get(name)
        label = f"{field.label}: " if field is not None and field.label else ""
        messages.extend(f"{label}{error}" for error in errors)
    return " ".join(messages)


# ---------------------------------------------------------------------------
# View
# ---------------------------------------------------------------------------

class GenerateRoomPlanView(FormView):
    """
    One page with two tabs: "default" (this form: seats numbered and drawn on the server) and
    "special" (labels placed by hand in the browser, drawn on the server by
    generate_manual_room_plans()). Open on the special tab with
    GenerateRoomPlanView.as_view(extra_context={"curr_tab": "special"}).
    """

    template_name = "public/rooms_plans.html"
    form_class = SeatingForm

    def get_initial(self) -> dict[str, Any]:
        """Settings from the URL (?rooms=CO_1,CM_1106&numbering_option=special...) when the page opens."""
        initial = super().get_initial()
        if self.request.method == "GET":
            initial.update(initial_from_query(SeatingForm, self.request.GET))
            # The rooms' order in the URL is the plans' order
            rooms = rooms_from_query(self.request.GET, "rooms", csv_choices())
            if rooms:
                initial["csv_file"] = rooms
                initial["room_order"] = json.dumps(rooms)
        return initial

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        base_context = super().get_context_data(**kwargs)
        view_context = ViewContext(
            base_dict=base_context,
            curr_tab="automatic"
        )

        # The prefix keeps the special form's names and ids apart from the default form's.
        # Its settings come from the URL, also after a POST (the script posts to the page's URL).
        manual_initial = initial_from_query(SeatingSpecialForm, self.request.GET, prefix="special")
        manual_rooms = rooms_from_query(self.request.GET, "special-rooms", image_choices())
        if manual_rooms:
            manual_initial["img_file"] = manual_rooms
        manual_form = SeatingSpecialForm(prefix="special", initial=manual_initial)

        # non generic context variables
        view_context.update(
            forms={
                "default": base_context["form"],
                "manual": manual_form,
            },
            # What url-state.ts leaves out of the URL
            url_defaults={
                "default": url_defaults(base_context["form"]),
                "manual": url_defaults(manual_form),
            },
            manual_prefix=self.request.GET.get("special-prefix", ""),
        )

        return view_context.as_dict()

    # Returns a FileResponse for downloads: django-stubs types form_valid() as returning an HttpResponse,
    # which a FileResponse isn't (both are HttpResponseBase, and Django accepts either)
    def form_valid(self, form: SeatingForm) -> HttpResponseBase:  # pyright: ignore[reportIncompatibleMethodOverride]
        data = form.cleaned_data
        token = get_user_token(self.request)
        try:
            plan = plan_request(data, token)
        except PlanRequestError as error:
            return HttpResponse(str(error), status=error.status)
        rooms = plan.rooms

        # Only remove this user's previous exports, not everyone's
        remove_files(EXPORT_DIR, f"*_{token}_export.*")

        # Download: one PDF with a page per room, or a PDF per room (in a ZIP when there are several)
        download = self.request.POST.get("action") == "download"
        per_room = download and data["pdf_output"] == PDF_PER_ROOM
        pdf_name = f"seat_map_{token}_export.pdf" if download and not per_room else None

        try:
            pdf_paths = generate_plans(
                rooms,
                numbering_option=plan.numbering_option,
                special_entries=plan.special_entries,
                shape=plan.shape,
                pdf_file=pdf_name,
                pdf_per_room=per_room,
            )
        except RoomPlanError as error:
            return HttpResponse(f"Error during plan generation: {error}", status=500)

        export_paths = [EXPORT_DIR / room.export_file for room in rooms]

        if download:
            return pdf_download(
                pdf_paths,
                [Path(room.image_file).stem for room in rooms],
                per_room=per_room,
                zip_path=EXPORT_DIR / f"seat_map_{token}_export.zip",
            )

        # "preview" (and the default). The bound form keeps room_order, so the plans
        # come back in the same order.
        return render(
            self.request,
            self.template_name,
            self.get_context_data(
                form=form,
                curr_tab="default",
                export_files=[reverse("room_plan_file", args=["export", path.name]) for path in export_paths],
            ),
        )


# ---------------------------------------------------------------------------
# Room plan images and metadata (open to anonymous users, see LOGIN_REQUIRED_IGNORE_PATHS)
# ---------------------------------------------------------------------------


def get_room_plan_info(request: HttpRequest, room: str) -> JsonResponse:
    """
    A room plan's metadata, looked up like the map images ("CO_1", "CO_1.csv" and "CO_1.jpg"
    all give CO_1):

        {"room": "CO_1", "csv_file": "CO_1.csv", "seats": 42}

    seats is null when the room has no seat list (manual-only plan) or it can't be read.
    """
    name = Path(room).stem
    csv_file = find_room_csv(name)
    if csv_file is None and find_room_image(name) is None:
        raise Http404

    seats = count_seats(CSV_DIR / csv_file) if csv_file else None
    return JsonResponse({"room": name, "csv_file": csv_file, "seats": seats})


@require_POST
def room_plan_previews(request: HttpRequest) -> JsonResponse:
    """
    Automatic tab: redraw the previews of some rooms with the form's settings, as the page changes.
    Posted by plan-previews.ts: the default form's fields (with the special file, which isn't kept on the
    server), and "preview_rooms" (a JSON list of
    csv_file values, the rooms to draw). The ranges are computed for every selected room, since
    they depend on each other, but only the rooms asked for are drawn:

        {"ranges": {"CO_1.csv": [1, 80], ...}, "special_count": null,
         "plans": {"CO_1.csv": "/rooms_plans/export/CO_1_..._export.jpg?v=1734520000000"}}

    A room asked for without a plan in "plans" has no numbers: its plain map is shown.
    Errors: {"error": "message for the user"}.
    """
    form = SeatingForm(request.POST, request.FILES)
    if not form.is_valid():
        return JsonResponse({"error": form_errors_text(form)}, status=400)

    try:
        wanted: Any = json.loads(request.POST.get("preview_rooms", "[]"))
    except ValueError:
        wanted = None
    if not isinstance(wanted, list):
        return JsonResponse({"error": "Invalid request."}, status=400)

    data = form.cleaned_data
    token = get_user_token(request)
    try:
        plan = plan_request(data, token)
    except PlanRequestError as error:
        return JsonResponse({"error": str(error)}, status=error.status)

    rooms = [room for room in plan.rooms if room.csv_file in wanted]
    try:
        generate_plans(rooms, numbering_option=plan.numbering_option, special_entries=plan.special_entries,
                       shape=plan.shape)
    except RoomPlanError as error:
        return JsonResponse({"error": f"Error during plan generation: {error}"}, status=500)

    # The same file is rewritten each time: a new URL, so the browser doesn't show its cached copy
    version = time.time_ns() // 1_000_000
    return JsonResponse({
        "ranges": {csv_file: list(seat_range) for csv_file, seat_range in zip(plan.csv_files, plan.ranges)},
        "special_count": len(plan.special_entries) if plan.special_entries is not None else None,
        "plans": {
            room.csv_file: f"{reverse('room_plan_file', args=['export', room.export_file])}?v={version}"
            for room in rooms
        },
    })


def special_file_sample(request: HttpRequest) -> HttpResponse:
    """A sample special numbering file to download: a label column and an optional color column."""
    response = HttpResponse(
        content_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="special_numbering_sample.csv"'},
    )
    writer = csv.writer(response)  # quotes "rgb(0, 128, 0)", whose commas would split it otherwise
    writer.writerow([SPECIAL_LABEL_COLUMN, SPECIAL_COLOR_COLUMN])
    writer.writerows(SPECIAL_SAMPLE_ROWS)
    return response


@require_POST
def generate_manual_room_plans(request: HttpRequest) -> HttpResponseBase:
    """Manual tab: the PDFs of the labels placed by hand (JSON request, see parse_manual_request())."""
    try:
        payload = json.loads(request.body)
    except ValueError:  # also an encoding error
        return HttpResponseBadRequest("Invalid request.")

    token = get_user_token(request)
    try:
        rooms, shape, pdf_output = parse_manual_request(payload, token)
    except ValueError as error:
        return HttpResponseBadRequest(str(error))

    per_room = pdf_output == PDF_PER_ROOM
    pdf_name = None if per_room else f"seat_map_{token}_manual.pdf"

    # Only this user's previous Manual files
    remove_files(EXPORT_DIR, f"*_{token}_manual.*")

    try:
        pdf_paths = generate_manual_plans(rooms, shape=shape, pdf_file=pdf_name, pdf_per_room=per_room)
    except RoomPlanError as error:
        return HttpResponse(f"Error during plan generation: {error}", status=500)

    return pdf_download(
        pdf_paths,
        [Path(room.image_file).stem for room in rooms],
        per_room=per_room,
        zip_path=EXPORT_DIR / f"seat_map_{token}_manual.zip",
    )


def get_room_plan_file(request: HttpRequest, folder: str, filename: str) -> FileResponse:
    """
    Serve a room plan image.

    map:    looked up by room name, with or without extension ("CO_1", "CO_1.csv" and
            "CO_1.jpg" all give the CO_1 plan), so both room selects can use it.
    export: only readable by the session that generated it.
    """
    if folder == "map":
        path = find_room_image(filename)
        if path is None:
            raise Http404
        return FileResponse(path.open("rb"))

    if folder == "export":
        token = request.session.get("user_token")
        if not token:
            raise Http404

        # Only accept a bare filename: no separators, no "..", no absolute paths
        if Path(filename).name != filename or "\\" in filename:
            raise Http404

        export_dir = EXPORT_DIR.resolve()
        path = (export_dir / filename).resolve()
        if path.parent != export_dir or not path.is_file():
            raise Http404

        # Check the token against what will actually be served
        if f"_{token}_export" not in path.name:
            raise Http404

        return FileResponse(path.open("rb"))

    raise Http404