import csv
import logging
import math
import re
import statistics
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.colors import Blacker, Color, HexColor, Whiter, black, cssParse, getAllNamedColors
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFError, TTFont
from reportlab.pdfgen.canvas import Canvas

logger = logging.getLogger(__name__)

ROOMS_PLANS_ROOT = Path(settings.ROOMS_PLANS_ROOT)
MAP_DIR = ROOMS_PLANS_ROOT / "map"
CSV_DIR = ROOMS_PLANS_ROOT / "csv"
EXPORT_DIR = ROOMS_PLANS_ROOT / "export"
SPECIAL_DIR = ROOMS_PLANS_ROOT / "csv_special_numbers"
FONT_PATH = ROOMS_PLANS_ROOT / "NotoSans-Bold.ttf"
FONT_NAME = "NotoSans-Bold"  # as registered in the PDF

# Every PDF page is A4 wide, its height following the plan's proportions. The plan is scaled when it
# is drawn on the page, not resampled: the PDF keeps the image's full resolution.
PDF_PAGE_WIDTH = A4[0]

# ---- Seat marks -------------------------------------------------------------
# Sizes are in pixels of the plan image (scaled with the plan on the PDF page).
# A mark's diameter is MARK_SPACING_RATIO x the room's typical distance between neighbouring seats,
# so marks scale with each plan and leave a gap between them (2/3: a gap of half a mark).
MARK_SPACING_RATIO = 2 / 3
MIN_MARK_RADIUS = 8
MAX_MARK_RADIUS = 60
DEFAULT_MARK_RADIUS = 11       # reference size (line width), and the smallest fallback below
FALLBACK_RADIUS_RATIO = 1 / 120  # fewer than 2 seats (no spacing to measure): radius = this x image width
SQUARE_TO_CIRCLE = 9 / 11      # half side of a square mark, for a circle mark of radius 1
MARK_FILL_OPACITY = 0.7        # light fill: the seat drawn on the plan shows through a little
DARK_MARK_FILL_OPACITY = 0.9   # dark fill (behind a light color): less see-through, so it stays dark
TEXT_WIDTH_FIT = 0.8           # the longest number takes at most this share of the mark's width
TEXT_HEIGHT_FIT = 1.1          # font size at most this x the radius
TEXT_OUTLIER_WIDTH = 1.5       # labels wider than this x the median get a smaller font of their own
OUTLINE_COLOR = "black"

# ---- Colors -----------------------------------------------------------------
RGB = tuple[int, int, int]
TEXT_COLOR: RGB = (255, 0, 0)       # numbers without a color of their own
FILL_COLOR: RGB = (255, 255, 255)
# A colored number gets a background of its own hue: the color mixed with black (dark shade) or
# white (light tint), whichever reads better. Shares of the color kept, most tinted first: the
# first share at which a shade is readable enough is used.
BACKGROUND_SHARES = (0.25, 0.15, 0.05, 0.0)
LIGHT_TINT_FACTOR = 0.4             # light tints keep less of the color (0.25 -> 10%): a pale tint
MIN_CONTRAST = 4.5                  # WCAG 2.1 contrast ratio for normal text

# Special file: an "id" column (the text written on the seat) and an optional "color" column
SPECIAL_ID_COLUMN = "id"
SPECIAL_COLOR_COLUMN = "color"

# Accepted headers of a seat file (any case); a file can also have no header
SEAT_HEADERS = (["x", "y"], ["x", "y", "label"])


class RoomPlanError(Exception):
    """A plan can't be generated; the message is meant for the user."""


@dataclass(frozen=True)
class RoomPlan:
    """One room to draw: plan image, seat coordinates, output file and seat range."""

    image_file: str   # in map/
    csv_file: str     # in csv/, one "x,y" or "x,y,label" row per seat (see read_seat_coordinates)
    export_file: str  # preview image written to export/
    first_seat: int
    last_seat: int


@dataclass(frozen=True)
class SeatMark:
    x: int
    y: int
    text: str
    font_size: float = 0
    text_color: RGB = TEXT_COLOR
    fill_color: RGB = FILL_COLOR


@dataclass(frozen=True)
class SpecialEntry:
    """One row of the special file: the id written on a seat, and its color (None: the default red)."""

    id: str
    color: RGB | None = None


@dataclass(frozen=True)
class ManualRoom:
    """One room of the Manual tab: labels placed by hand on its plan, in % of the image."""

    image_file: str   # in map/
    export_file: str  # base name of its files in export/ (its PDF is this name with .pdf)
    labels: list[tuple[float, float, str]]  # (x %, y %, text)


@dataclass(frozen=True)
class ManualRoom:
    """One room of the Manual tab: labels placed by hand on its plan, in % of the image."""

    image_file: str   # in map/
    export_file: str  # base name of its files in export/ (its PDF is this name with .pdf)
    labels: list[tuple[float, float, str]]  # (x %, y %, text)


@dataclass(frozen=True)
class RoomLayout:
    """What to draw on one plan: the same for the preview image and the PDF page."""

    image_file: str   # in map/
    export_file: str  # preview image in export/; the room's own PDF is this name with .pdf
    width: int
    height: int
    radius: float
    marks: list[SeatMark]


# ---------------------------------------------------------------------------
# CSV reading
# ---------------------------------------------------------------------------

def _read_rows(path: Path) -> list[list[str]]:
    """Non-empty CSV rows, with every cell stripped. Raises OSError if the file can't be opened."""
    try:
        # utf-8-sig: a BOM (added by Excel) isn't part of the first cell
        with path.open(newline="", encoding="utf-8-sig") as file:
            rows = ([cell.strip() for cell in row] for row in csv.reader(file))
            return [row for row in rows if any(row)]
    except UnicodeDecodeError as error:
        raise RoomPlanError(f"{path.name}: not a UTF-8 text file") from error


def _is_number(value: str) -> bool:
    try:
        float(value)
    except ValueError:
        return False
    return True


def read_seat_coordinates(path: Path) -> list[tuple[int, int]]:
    """
    The seats of a room plan, in numbering order: the (x, y) of each seat, in pixels of the plan image.

    Rows are "x,y" or "x,y,label". A first row that isn't numbers is a header ("x,y" or "x,y,label",
    any case) and is skipped. When every seat has a number as its label, seats are sorted by label,
    so rows saved out of order still number right; otherwise they stay in row order.
    Raises RoomPlanError if a row is wrong, OSError if the file can't be opened.
    """
    rows = _read_rows(path)

    if rows and not _is_number(rows[0][0]):
        header = rows.pop(0)
        if [name.lower() for name in header] not in SEAT_HEADERS:
            raise RoomPlanError(f"{path.name}, row 1: expected the header \"x,y\" or \"x,y,label\", "
                                f"got \"{','.join(header)}\"")
        first_row_no = 2
    else:
        first_row_no = 1

    seats: list[tuple[int, int, str]] = []
    for row_no, row in enumerate(rows, start=first_row_no):
        try:
            x, y = round(float(row[0])), round(float(row[1]))
        except (IndexError, ValueError) as error:
            raise RoomPlanError(f"{path.name}, row {row_no}: expected \"x,y\" or \"x,y,label\", "
                                f"got \"{','.join(row)}\"") from error
        seats.append((x, y, row[2] if len(row) > 2 else ""))

    if seats and all(label.isdigit() for _, _, label in seats):
        seats.sort(key=lambda seat: int(seat[2]))  # sort() is stable: equal labels keep their row order

    return [(x, y) for x, y, _ in seats]


def count_seats(path: Path) -> int | None:
    """Number of seats of a room plan, counted the way they are drawn (None if the file can't be read)."""
    try:
        return len(read_seat_coordinates(path))
    except (RoomPlanError, OSError):
        logger.warning("Can't count the seats of %s", path, exc_info=True)
        return None


def parse_color(value: str) -> RGB:
    """
    A color as written in the special file: a name ("orange"), hex ("#f80", "#ff8800"), or
    rgb() / hsl() ("rgb(255, 136, 0)"), any case. Raises ValueError if it isn't one.

    Uses ReportLab's parsers one by one rather than toColor(), which also tries Python literals and,
    depending on the configuration, an evaluator: not for text from an uploaded file.
    """
    text = value.strip().lower()
    if re.fullmatch(r"#[0-9a-f]{3}", text):
        text = "#" + "".join(digit * 2 for digit in text[1:])  # HexColor only reads 6 digits

    if re.fullmatch(r"#[0-9a-f]{6}", text):
        color = HexColor(text)
    elif re.match(r"(rgb|hsl)a?\(", text):
        color = cssParse(text)  # ValueError for a wrong number of values; alpha is ignored below
    else:
        color = getAllNamedColors().get(text)
    if color is None:
        raise ValueError(f"unknown color: {value}")
    return _to_rgb(color)


def read_special_file(path: Path) -> list[SpecialEntry]:
    """
    The rows of a special file, in order. With a header, its "id" column holds the ids and its
    optional "color" column their colors (columns in any order, any case); without one, the ids are
    the first column and the colors the second. An empty color means the default.
    Raises RoomPlanError for a missing id or an unknown color, OSError if the file can't be opened.
    """
    rows = _read_rows(path)
    id_column, color_column, first_row_no = 0, 1, 1

    if rows:
        header = [name.lower() for name in rows[0]]
        if SPECIAL_ID_COLUMN in header:
            id_column = header.index(SPECIAL_ID_COLUMN)
            color_column = header.index(SPECIAL_COLOR_COLUMN) if SPECIAL_COLOR_COLUMN in header else -1
            rows, first_row_no = rows[1:], 2

    entries: list[SpecialEntry] = []
    for row_no, row in enumerate(rows, start=first_row_no):
        seat_id = row[id_column] if id_column < len(row) else ""
        if not seat_id:
            raise RoomPlanError(f"{path.name}, row {row_no}: missing id")

        color_text = row[color_column] if 0 <= color_column < len(row) else ""
        try:
            color = parse_color(color_text) if color_text else None
        except ValueError as error:
            raise RoomPlanError(f"{path.name}, row {row_no}: unknown color \"{color_text}\" "
                                f"(use a name, #hex or rgb())") from error
        entries.append(SpecialEntry(seat_id, color))
    return entries


# ---------------------------------------------------------------------------
# Colors: a background that keeps a colored number readable
# ---------------------------------------------------------------------------

def _to_rgb(color: Color) -> RGB:
    red, green, blue = color.rgb()
    return round(red * 255), round(green * 255), round(blue * 255)


def _pdf_color(color: RGB) -> Color:
    return Color(color[0] / 255, color[1] / 255, color[2] / 255)


def relative_luminance(color: RGB) -> float:
    """WCAG 2.1 relative luminance, from 0 (black) to 1 (white)."""
    def linear(channel: int) -> float:
        value = channel / 255
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    red, green, blue = (linear(channel) for channel in color)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast_ratio(first: RGB, second: RGB) -> float:
    """WCAG 2.1 contrast ratio between two colors, from 1 (same) to 21 (black on white)."""
    lighter, darker = sorted((relative_luminance(first), relative_luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def background_for(text_color: RGB) -> RGB:
    """
    A background for a number written in `text_color`: the color mixed with black or white (ReportLab's
    Blacker / Whiter), as tinted as it can be while readable, on whichever side reads better: yellow gets
    a dark shade, navy a light tint. If even black and white aren't enough, the better of the two.
    """
    text = _pdf_color(text_color)
    for share in BACKGROUND_SHARES:
        shades = [_to_rgb(Blacker(text, share)), _to_rgb(Whiter(text, share * LIGHT_TINT_FACTOR))]
        readable = [shade for shade in shades if contrast_ratio(text_color, shade) >= MIN_CONTRAST]
        if readable:
            return max(readable, key=lambda shade: contrast_ratio(text_color, shade))
    return max([(0, 0, 0), (255, 255, 255)], key=lambda shade: contrast_ratio(text_color, shade))


def mark_colors(color: RGB | None) -> tuple[RGB, RGB]:
    """(text, background) of a mark: the defaults without a color, else the color and its background."""
    if color is None:
        return TEXT_COLOR, FILL_COLOR
    return color, background_for(color)


def fill_opacity(fill_color: RGB) -> float:
    """A dark background is less see-through, or the plan behind it would wash it out."""
    return DARK_MARK_FILL_OPACITY if relative_luminance(fill_color) < 0.2 else MARK_FILL_OPACITY


# ---------------------------------------------------------------------------
# Layout: which number goes where, and how big
# ---------------------------------------------------------------------------

def mark_radius(seats: Sequence[tuple[int, int]], image_width: int) -> float:
    """
    Radius of a room's seat marks: from the median distance between each seat and its nearest
    neighbour (the median, so a few seats squeezed together or set apart don't decide the size).
    With fewer than 2 seats, a share of the image's width.
    """
    nearest: list[float] = []
    for index, (x, y) in enumerate(seats):
        distances = [math.dist((x, y), other) for other_index, other in enumerate(seats) if other_index != index]
        distances = [distance for distance in distances if distance > 0]  # duplicate coordinates
        if distances:
            nearest.append(min(distances))

    if not nearest:
        return min(max(image_width * FALLBACK_RADIUS_RATIO, DEFAULT_MARK_RADIUS), MAX_MARK_RADIUS)
    radius = statistics.median(nearest) * MARK_SPACING_RATIO / 2
    return min(max(radius, MIN_MARK_RADIUS), MAX_MARK_RADIUS)


def _register_pdf_font() -> None:
    if FONT_NAME not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(FONT_NAME, str(FONT_PATH)))


def font_sizes_for(texts: Sequence[str], radius: float) -> list[float]:
    """
    A font size for each label, so it fits inside its mark. The room's labels share one size, the
    largest at which they all fit, so numbers look alike. A label much wider than the others (e.g. a
    long special number) doesn't shrink them all: it gets a smaller size of its own.
    """
    height_limit = radius * TEXT_HEIGHT_FIT
    max_width = 2 * radius * TEXT_WIDTH_FIT
    widths = [pdfmetrics.stringWidth(text, FONT_NAME, 1) for text in texts]  # at font size 1

    def fit(width: float) -> float:
        return min(height_limit, max_width / width) if width else height_limit

    shown = [width for width in widths if width > 0]
    if not shown:
        return [height_limit for _ in texts]
    usual_limit = statistics.median(shown) * TEXT_OUTLIER_WIDTH
    room_size = fit(max(width for width in shown if width <= usual_limit))
    return [min(room_size, fit(width)) for width in widths]


def room_layout(room: RoomPlan, *, special_entries: list[SpecialEntry] | None) -> RoomLayout:
    """
    Number the seats of `room` and size its marks. Raises RoomPlanError / OSError for a bad file.

    With special_entries, the room's seats get the entries first_seat to last_seat (1-based) of the
    special file, in their colors; otherwise the numbers first_seat to last_seat.
    """
    seats = read_seat_coordinates(CSV_DIR / room.csv_file)
    with Image.open(MAP_DIR / room.image_file) as image:
        width, height = image.size

    marks: list[SeatMark] = []
    number = room.first_seat
    for x, y in seats:
        if number > room.last_seat:
            break

        if special_entries is not None:
            # Special numbering: `number` is the entry's position in the file (1-based)
            if number > len(special_entries):
                break
            entry = special_entries[number - 1]
            text_color, fill_color = mark_colors(entry.color)
            marks.append(SeatMark(x, y, entry.id, text_color=text_color, fill_color=fill_color))
        else:
            marks.append(SeatMark(x, y, str(number)))

        number += 1

    # From all the seats: the marks are the same size however many are numbered
    radius = mark_radius(seats, width)
    return _sized_layout(room.image_file, room.export_file, width, height, radius, marks)


def _sized_layout(image_file: str, export_file: str, width: int, height: int, radius: float,
                  marks: list[SeatMark]) -> RoomLayout:
    """The layout with a font size for each mark's text."""
    sizes = font_sizes_for([mark.text for mark in marks], radius)
    marks = [
        SeatMark(mark.x, mark.y, mark.text, size, mark.text_color, mark.fill_color)
        for mark, size in zip(marks, sizes)
    ]
    return RoomLayout(image_file, export_file, width, height, radius, marks)


def manual_room_layout(room: ManualRoom) -> RoomLayout:
    """A Manual room's labels on its plan, sized from the spacing of the labels themselves."""
    with Image.open(MAP_DIR / room.image_file) as image:
        width, height = image.size

    marks = [SeatMark(round(x * width / 100), round(y * height / 100), text) for x, y, text in room.labels]
    radius = mark_radius([(mark.x, mark.y) for mark in marks], width)
    return _sized_layout(room.image_file, room.export_file, width, height, radius, marks)


# ---------------------------------------------------------------------------
# Drawing: preview image (Pillow) and PDF page (ReportLab)
# ---------------------------------------------------------------------------

@lru_cache(maxsize=32)
def _image_font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_PATH), size)


def _text_baseline(center_y: float, font_size: float) -> float:
    """Baseline that centres a number vertically on its mark (PDF coordinates, y going up)."""
    ascent, descent = pdfmetrics.getAscentDescent(FONT_NAME, font_size)
    return center_y - (ascent + descent) / 2


def _draw_preview(layout: RoomLayout, shape: str) -> None:
    """The plan with its seat marks as an image in export/, for the preview on the page."""
    with Image.open(MAP_DIR / layout.image_file) as source:
        image = source.convert("RGBA")

    # Marks on a transparent layer, so their fill can be partly transparent
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    line_width = max(1, round(layout.radius / DEFAULT_MARK_RADIUS))
    half = layout.radius * SQUARE_TO_CIRCLE

    for mark in layout.marks:
        x, y, r = mark.x, mark.y, layout.radius
        fill = (*mark.fill_color, round(255 * fill_opacity(mark.fill_color)))
        if shape == "circle":
            draw.ellipse([(x - r, y - r), (x + r, y + r)], fill=fill, outline=OUTLINE_COLOR, width=line_width)
        elif shape == "square":
            draw.rectangle([(x - half, y - half), (x + half, y + half)], fill=fill, outline=OUTLINE_COLOR,
                           width=line_width)
        if mark.text:
            font = _image_font(max(1, round(mark.font_size)))
            draw.text((x, y), mark.text, fill=mark.text_color, anchor="mm", font=font)

    # RGB: red stays red on grayscale plans, and the preview can be saved as JPEG
    Image.alpha_composite(image, overlay).convert("RGB").save(EXPORT_DIR / layout.export_file)


def _draw_pdf_page(pdf: Canvas, layout: RoomLayout, shape: str) -> None:
    """
    One PDF page, A4 wide: the plan image, then the marks and numbers as vectors.
    Everything is drawn in pixels of the plan, scaled to the page width.
    """
    scale = PDF_PAGE_WIDTH / layout.width
    pdf.setPageSize((PDF_PAGE_WIDTH, layout.height * scale))
    pdf.scale(scale, scale)

    # A JPEG plan is embedded as it is: not resampled nor re-compressed, only scaled on the page
    pdf.drawImage(str(MAP_DIR / layout.image_file), 0, 0, layout.width, layout.height, mask="auto")

    r = layout.radius
    half = r * SQUARE_TO_CIRCLE
    pdf.setLineWidth(max(1.0, r / DEFAULT_MARK_RADIUS))
    pdf.setStrokeColor(black)

    for mark in layout.marks:
        x, y = mark.x, layout.height - mark.y  # PDF y goes up from the bottom

        pdf.setFillColor(_pdf_color(mark.fill_color), alpha=fill_opacity(mark.fill_color))
        if shape == "circle":
            pdf.circle(x, y, r, stroke=1, fill=1)
        elif shape == "square":
            pdf.rect(x - half, y - half, 2 * half, 2 * half, stroke=1, fill=1)

        if mark.text:
            pdf.setFillColor(_pdf_color(mark.text_color), alpha=1)
            pdf.setFont(FONT_NAME, mark.font_size)
            pdf.drawCentredString(x, _text_baseline(y, mark.font_size), mark.text)

    pdf.showPage()


def _write_pdf(path: Path, layouts: Sequence[RoomLayout], shape: str, *, title: str) -> Path:
    """A PDF with one page per layout, in order."""
    pdf = Canvas(str(path))
    pdf.setTitle(title)
    for layout in layouts:
        _draw_pdf_page(pdf, layout, shape)
    pdf.save()
    return path


def _write_pdfs(layouts: Sequence[RoomLayout], shape: str, *, pdf_file: str | None,
                pdf_per_room: bool) -> list[Path]:
    """
    PDFs in export/: with pdf_file, a single PDF with one page per room, in order; with pdf_per_room,
    one PDF per room, named like its layout's export_file with .pdf. Returns them in the order of `layouts`.
    """
    pdf_paths: list[Path] = []
    if pdf_file:
        pdf_paths.append(_write_pdf(EXPORT_DIR / pdf_file, layouts, shape, title="Seat maps"))
    if pdf_per_room:
        for layout in layouts:
            path = EXPORT_DIR / Path(layout.export_file).with_suffix(".pdf").name
            pdf_paths.append(_write_pdf(path, [layout], shape, title=Path(layout.image_file).stem))
    return pdf_paths


@contextmanager
def _plan_errors() -> Iterator[None]:
    """Turn file and font errors into a RoomPlanError with a message for the user."""
    try:
        _register_pdf_font()  # also gives the text widths used to size the numbers
        yield
    except TTFError as error:
        logger.exception("Room plan font missing or unreadable")
        raise RoomPlanError(f"Missing or unreadable font: {FONT_PATH.name}") from error
    except FileNotFoundError as error:
        logger.exception("Room plan file missing")
        raise RoomPlanError(f"Missing file: {Path(str(error.filename)).name}") from error
    except OSError as error:
        logger.exception("Room plan generation failed")
        raise RoomPlanError(f"Could not read or write a plan file: {error}") from error


def generate_plans(
    rooms: Sequence[RoomPlan],
    *,
    numbering_option: str,
    special_file: str,
    shape: str,
    pdf_file: str | None = None,
    pdf_per_room: bool = False,
) -> list[Path]:
    """
    Automatic tab: number the seats of every room and draw them, as a preview image per room in
    export/ (RoomPlan.export_file), and as PDFs (see _write_pdfs). Returns the PDFs written.

    special_file is a file name in csv_special_numbers/, or "" for none (see read_special_file()).
    With special numbering, its ids (and colors) are written on the seats: each room's first_seat
    and last_seat are then positions in the file.
    Raises RoomPlanError with a message for the user.
    """
    special_path = SPECIAL_DIR / special_file if special_file else None
    special_numbering = numbering_option == "special"

    if special_numbering and special_path is None:
        raise RoomPlanError("Special numbering needs a special numbering CSV file.")

    with _plan_errors():
        # Read the special file once for all rooms
        special_entries = read_special_file(special_path) if special_numbering and special_path else None

        layouts = [
            room_layout(room, special_entries=special_entries) for room in rooms
        ]
        for layout in layouts:
            _draw_preview(layout, shape)

        return _write_pdfs(layouts, shape, pdf_file=pdf_file, pdf_per_room=pdf_per_room)


def generate_manual_plans(
    rooms: Sequence[ManualRoom],
    *,
    shape: str,
    pdf_file: str | None = None,
    pdf_per_room: bool = False,
) -> list[Path]:
    """
    Manual tab: draw the labels placed by hand on each plan, as PDFs (see _write_pdfs), with the same
    marks as the Automatic tab. Returns the PDFs written. Raises RoomPlanError with a message for the user.
    """
    with _plan_errors():
        layouts = [manual_room_layout(room) for room in rooms]
        return _write_pdfs(layouts, shape, pdf_file=pdf_file, pdf_per_room=pdf_per_room)