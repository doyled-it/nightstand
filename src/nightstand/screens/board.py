"""The board screen: a white canvas of outlined tiles, one per slot.

``render_board`` draws every filled slot of a board with the renderer
registered for its block type in ``BLOCK_RENDERERS``. Only the time block has
a real look here; every other block type uses ``placeholder_block`` (tile
outline, header with the block's name, "No look yet") until its look lands.

Look conventions (see the approved mockup): rounded tiles with a 3 px black
outline and a header band (a light tint per block, or black), wide Inter Black
numerals, black on white. A block whose data is missing or stale keeps the same
tile under a yellow header strip. A stale block that still has data keeps its last
value in the body, drawn by the same renderer as a live one, and the strip reads
"Garage: no data since 09:12". A block with no data at all reads "Garage: stale"
over "No data", so a dead source never blanks a tile.
Everything is drawn in the six pure colors and tint targets; the targets become
ordered dithers (``screens.blocks.tints``) just before the final snap, so every
pixel is one of the six.

The block looks live in ``screens/blocks/``, one module per block type. A
renderer reads only the block's shown value and the stale flag (plus, for the
calendar, titles and colors; for the printer, the job name on a large slot), so
two documents with equal shown values draw identical pixels.

The time block shows the render time floored to 15 minutes under an "As of"
header, never a live clock: a frame that redraws every few minutes must not
pretend to be a clock. Times are 12 hour with a small AM or PM (``Pen.clock``).

A renderer that raises is replaced by the stale look of that tile; the board
always renders.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, tzinfo

from PIL import Image, ImageDraw, ImageFont

from nightstand.boards.layouts import PANEL_SIZE, SLOTS, Slot
from nightstand.boards.shown import CALENDAR_EMPTY, ShownValue, floor_time
from nightstand.palette import PURE, RGB, to_six_colors
from nightstand.screens.blocks import BLOCK_LOOKS as _LOOKS
from nightstand.screens.blocks import BLOCK_RENDERERS as _LOOK_RENDERERS
from nightstand.screens.blocks.kit import INK, Look, Pen, cap
from nightstand.screens.blocks.tints import T, Tints, apply_tints
from nightstand.sources.boarddata import BlockDoc
from nightstand.sources.framecontrol import Board, BoardSlot
from nightstand.sources.weather import Forecast
from nightstand.text import Weight, clock12, clock12_parts
from nightstand.text import font as bundled_font

logger = logging.getLogger(__name__)

BLACK, WHITE, YELLOW = PURE["black"], PURE["white"], PURE["yellow"]

FontLoader = Callable[[Weight, int], ImageFont.FreeTypeFont]

#: Header names. The time block's header reads "As of" (see the module doc).
TITLES = {
    "time": "As of",
    "weather": "Weather",
    "temp": "Indoors",
    "calendar": "Today",
    "garage": "Garage",
    "litter": "Litter box",
    "printer": "3D printer",
    "claude": "Claude Code",
}

WEEKDAYS = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)
MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


@dataclass(frozen=True)
class BlockView:
    """Everything a renderer may use for one slot.

    ``doc`` is the hub envelope (``None`` for time and weather), ``value`` the
    shown value the planner compared, ``stale`` whether the block is stale, and
    ``forecast`` the frame's own forecast for a weather block.
    """

    block: str
    options: dict
    doc: BlockDoc | None
    value: ShownValue
    stale: bool
    forecast: Forecast | None = None


@dataclass(frozen=True)
class Tile:
    """A drawn tile: the slot, and the inner box for the block's content."""

    slot: Slot
    ix: int
    iy: int
    iw: int
    ih: int
    body: RGB = WHITE
    ink: RGB = BLACK


@dataclass(frozen=True)
class RenderContext:
    now: datetime
    tz: tzinfo | None
    fonts: FontLoader
    #: The calendar colors this render draws; ``render_board`` dithers them.
    tints: Tints = field(default_factory=Tints)


Renderer = Callable[[ImageDraw.ImageDraw, Tile, BlockView, RenderContext], None]


def render_board(
    board: Board,
    layout: str | None,
    block_values: Sequence[BlockView | None],
    now: datetime,
    fonts: FontLoader = bundled_font,
    tz: tzinfo | None = None,
) -> Image.Image:
    """Render ``board`` as an 800x480 six-color image.

    ``block_values`` has one entry per slot, ``None`` for an empty slot or a
    value that is not known. A missing entry or a renderer failure draws the
    stale look of that tile.
    """
    layout = layout or board.layout
    canvas = Image.new("RGB", PANEL_SIZE, WHITE)
    draw = ImageDraw.Draw(canvas)
    context = RenderContext(now=now, tz=tz, fonts=fonts)
    for index, slot in enumerate(SLOTS[layout]):
        board_slot = board.slots[index] if index < len(board.slots) else None
        if board_slot is None:
            continue
        view = block_values[index] if index < len(block_values) else None
        _draw_slot(draw, slot, board_slot, view, context)
    return to_six_colors(apply_tints(canvas, context.tints))


def render_slot(
    slot: Slot,
    block: str,
    options: dict,
    view: BlockView | None,
    now: datetime,
    fonts: FontLoader = bundled_font,
    tz: tzinfo | None = None,
) -> Image.Image:
    """Render one slot alone on a white 800x480 canvas, as ``render_board`` would.

    The dither phase is the absolute pixel, so the slot's pixels equal those of
    the same slot in a full board. Used by the tile tests and sample sheets.
    """
    canvas = Image.new("RGB", PANEL_SIZE, WHITE)
    context = RenderContext(now=now, tz=tz, fonts=fonts)
    _draw_slot(ImageDraw.Draw(canvas), slot, BoardSlot(block, options), view, context)
    return to_six_colors(apply_tints(canvas, context.tints))


def _draw_slot(
    draw: ImageDraw.ImageDraw,
    slot: Slot,
    board_slot: BoardSlot,
    view: BlockView | None,
    context: RenderContext,
) -> None:
    block = board_slot.block
    if view is None:
        view = BlockView(block, board_slot.options, None, ("stale", None), True)
    title = TITLES.get(block, block)
    look_for = BLOCK_LOOKS.get(block)
    kept = _kept_view(block, view)
    if kept is None and not _is_live(block, view):
        _draw_stale(draw, slot, title, view, context)
        return
    since = _since(view.value, context.tz) if kept is not None else None
    body = kept if kept is not None else view
    if kept is not None and view.doc is not None and view.doc.as_of is not None:
        # The kept value is a snapshot: draw it with the clock of its last data.
        context = replace(context, now=view.doc.as_of)
    try:
        look = look_for(body, slot, context) if look_for is not None else None
        tile = draw_tile(
            draw,
            slot,
            title,
            False,
            context.fonts,
            look,
            strip=_strip_labels(title, since) if kept is not None else None,
        )
        BLOCK_RENDERERS.get(block, placeholder_block)(draw, tile, body, context)
    except Exception:  # a renderer must never stop the board
        # Never log the exception text: it could carry a title from the data.
        logger.warning("%s block failed to render; drawing its stale look", block)
        _draw_stale(draw, slot, title, view, context)


def _kept_view(block: str, view: BlockView) -> BlockView | None:
    """The live view a stale block keeps, from ``("stale", minute, live value)``.

    ``None`` unless the view is stale and carries a value of its own block type;
    anything malformed gets the "No data" look instead.
    """
    value = view.value
    if not (view.stale and isinstance(value, tuple) and len(value) == 3):
        return None
    inner = value[2]
    if value[0] != "stale" or block == "time":
        return None
    if not (isinstance(inner, tuple) and inner[:1] == (block,)):
        return None
    return replace(view, value=inner, stale=False)


def _strip_labels(title: str, since: str | None) -> tuple[str, ...]:
    """The strip text for a kept value, longest first; the first that fits is drawn."""
    if since:
        return (
            f"{title}: no data since {since}",
            f"{title}: no data {since}",
            f"{title}: stale",
            title,
        )
    return (f"{title}: no data", f"{title}: stale", title)


def _is_live(block: str, view: BlockView) -> bool:
    """Whether the view holds fresh data this block can draw."""
    if view.stale:
        return False
    if block == "time":
        return True
    value = view.value
    if block == "calendar" and value == CALENDAR_EMPTY:
        return True  # no calendars linked yet: live and empty
    return isinstance(value, tuple) and value[:1] == (block,)


def _draw_stale(draw, slot, title, view, context) -> None:
    tile = draw_tile(draw, slot, title, True, context.fonts)
    stale_body(draw, tile, view, context)


def _since(value: ShownValue, tz: tzinfo | None) -> str | None:
    """The clock time of the last good data, from a stale shown value."""
    if not (isinstance(value, tuple) and len(value) in (2, 3) and value[0] == "stale"):
        return None
    try:
        when = datetime.strptime(value[1], "%Y-%m-%dT%H:%MZ").replace(tzinfo=UTC)
        local = when.astimezone(tz) if tz is not None else when
        return clock12(local)
    except (TypeError, ValueError, OverflowError):
        return None


def stale_body(
    draw: ImageDraw.ImageDraw, tile: Tile, view: BlockView, context: RenderContext
) -> None:
    """The body of a stale or empty tile: "No data" and when the data was last good.

    It is drawn from the stale shown value only (the minute of the last good
    data), so it never changes between redraws of the same value.
    """
    p = Pen(draw, context.fonts)
    since = _since(view.value, context.tz)
    word = p.fit("No data", "black", tile.iw, tile.ih * 0.34, 44, 14)
    sub = f"since {since}" if since else None
    sub_font = p.font("bold", max(13, min(26, int(word.size * 0.6))))
    if sub:  # the time is never cut: shrink to the 12 px floor, then drop "since"
        start = max(12, sub_font.size)
        sub_font = p.fit(sub, "bold", tile.iw, 99, start, STRIP_FLOOR)
        if p.tw(sub, sub_font) > tile.iw:
            sub = since
            sub_font = p.fit(sub, "bold", tile.iw, 99, start, STRIP_FLOOR)
    gap = 10
    total = cap(word.size) + (gap + cap(sub_font.size) if sub else 0)
    y = tile.iy + (tile.ih - total) / 2
    cx = tile.ix + tile.iw / 2
    p.top(cx, y, "No data", word, BLACK, "m")
    if sub:
        p.top(cx, y + cap(word.size) + gap, sub, sub_font, BLACK, "m")


def draw_tile(
    draw: ImageDraw.ImageDraw,
    slot: Slot,
    title: str,
    stale: bool,
    fonts: FontLoader = bundled_font,
    look: Look | None = None,
    strip: Sequence[str] | None = None,
) -> Tile:
    """Draw the outlined tile with its header band, and return its inner box.

    ``look`` dresses a live tile (body color, tinted band, black plate, band
    text). A stale tile with no value to keep gets the plain white body and the
    yellow band. ``strip`` is a stale tile that keeps its value: the look still
    dresses the body, and the band is flat yellow with the first of these labels
    that fits the tile at the smallest font (the last one when none does).
    """
    kept = strip is not None
    stale = stale or kept
    look = Look() if look is None or (stale and not kept) else look
    x, y, w, h = slot.x, slot.y, slot.w, slot.h
    band = 28 if h >= 140 else 24
    radius = 14
    p = Pen(draw, fonts)
    ink = WHITE if look.plate else INK.get(look.body, BLACK)
    draw.rounded_rectangle([x, y, x + w - 1, y + h - 1], radius, fill=look.body)
    if stale:
        fill, band_ink = YELLOW, BLACK
        label = _fitting_label(
            draw, tuple(strip) if strip else (f"{title}: stale", title), w - 24, fonts
        )
    elif look.band is not None:
        fill, band_ink, label = look.band, BLACK, title
    else:
        fill, band_ink, label = BLACK, WHITE, title
    draw.rounded_rectangle(
        [x, y, x + w - 1, y + band],
        radius,
        fill=fill,
        corners=(True, True, False, False),
    )
    if look.plate:
        draw.rounded_rectangle(
            [x + 8, y + band + 6, x + w - 9, y + h - 9], 9, fill=BLACK
        )
    draw.rounded_rectangle([x, y, x + w - 1, y + h - 1], radius, outline=BLACK, width=3)
    if (look.band is not None or look.plate) and (not stale or kept):
        draw.line(
            [(x + 2, y + band + 1), (x + w - 3, y + band + 1)], fill=BLACK, width=3
        )
    meta = look.meta if not stale else None
    meta_font = p.font("bold", 17)
    meta_w = p.tw(meta, meta_font) + 16 if meta else 0
    label_font = fit_font(
        draw,
        label,
        "bold",
        w - 24 - meta_w,
        99,
        fonts,
        high=19 if h < 400 else 21,
        low=STRIP_FLOOR,
    )
    base = (x + 13, y + band / 2 + cap_height(label_font.size) / 2 + 1)
    style = look.title if look.band is not None and not stale else "plain"
    if style == "chip":
        # The chip stays below the band's top rows (the structure guard treats y 3
        # and 4 as pure fill) and its width snaps to 8 px, so a sub-pixel text
        # advance that differs between machines does not move its edge.
        pad = 7
        right = (
            x
            + 13
            + math.ceil((draw.textlength(label, font=label_font) + 2 * pad) / 8) * 8
            - pad
        )
        draw.rounded_rectangle(
            [x + 13 - pad, y + 5, right, y + band - 2],
            (band - 7) // 2,
            fill=BLACK,
        )
        draw.text(base, label, font=label_font, fill=WHITE, anchor="ls")
    elif style == "outline":
        draw.text(
            base,
            label,
            font=label_font,
            fill=WHITE,
            anchor="ls",
            stroke_width=2,
            stroke_fill=BLACK,
        )
    else:
        draw.text(base, label, font=label_font, fill=band_ink, anchor="ls")
    if meta:
        draw.text(
            (x + w - 13, y + band / 2 + cap_height(17) / 2 + 1),
            meta,
            font=meta_font,
            fill=band_ink,
            anchor="rs",
        )
    plate = 3 if look.plate else 0
    return Tile(
        slot,
        x + 13 + plate,
        y + band + 9,
        w - 26 - 2 * plate,
        h - band - 18,
        look.body,
        ink,
    )


cap_height = cap

STRIP_FLOOR = 12


def _fitting_label(draw, labels: tuple[str, ...], max_width: float, fonts) -> str:
    """The first label that fits ``max_width`` at the smallest strip font."""
    floor = fonts("bold", STRIP_FLOOR)
    for label in labels:
        if draw.textlength(label, font=floor) <= max_width:
            return label
    return labels[-1]


def fit_font(
    draw: ImageDraw.ImageDraw,
    text: str,
    weight: Weight,
    max_width: float,
    max_height: float = 9999,
    fonts: FontLoader = bundled_font,
    high: int = 240,
    low: int = 11,
) -> ImageFont.FreeTypeFont:
    """The largest font at which ``text`` fits ``max_width`` and ``max_height``."""
    for size in range(high, low - 1, -1):
        candidate = fonts(weight, size)
        if (
            draw.textlength(text, font=candidate) <= max_width
            and cap_height(size) <= max_height
        ):
            return candidate
    return fonts(weight, low)


def placeholder_block(
    draw: ImageDraw.ImageDraw, tile: Tile, view: BlockView, context: RenderContext
) -> None:
    """The stand-in for a block with no look yet. The panel has no grey, so
    "muted" is the regular weight at a modest size."""
    message = fit_font(
        draw, "No look yet", "regular", tile.iw, tile.ih * 0.3, context.fonts, 26, 12
    )
    draw.text(
        (tile.ix + tile.iw / 2, tile.iy + tile.ih / 2 + cap_height(message.size) / 2),
        "No look yet",
        font=message,
        fill=BLACK,
        anchor="ms",
    )


def time_block(
    draw: ImageDraw.ImageDraw, tile: Tile, view: BlockView, context: RenderContext
) -> None:
    """The time block: "as of" time, weekday chip and date, from the render time."""
    render_time = floor_time(context.now, context.tz)
    parts = clock12_parts(render_time)
    pen = Pen(draw, context.fonts)
    weekday = WEEKDAYS[render_time.weekday()]
    month = MONTHS[render_time.month - 1]
    ix, iy, iw, ih = tile.ix, tile.iy, tile.iw, tile.ih
    fonts = context.fonts
    horizontal = tile.slot.w > 1.5 * tile.slot.h
    if horizontal:
        size = _fit_clock(pen, parts, iw * 0.52, ih * 0.92)
        pen.clock(ix, iy + (ih - cap_height(size)) / 2, parts, "black", size, BLACK)
        rx = ix + iw * 0.58
        chip_font = fit_font(draw, weekday, "black", iw * 0.4, ih * 0.3, fonts, 40)
        chip_h = cap_height(chip_font.size) + 16
        _chip(draw, rx, iy + ih * 0.06, weekday, chip_font, 12, chip_h)
        date = f"{render_time.day} {month if iw > 500 else month[:3]}"
        date_font = fit_font(draw, date, "bold", iw * 0.4, ih * 0.3, fonts, 40, 20)
        _top(draw, rx + 2, iy + ih * 0.06 + chip_h + max(8, ih * 0.08), date, date_font)
        return
    size = _fit_clock(pen, parts, iw, ih * (0.62 if ih > 150 else 0.6))
    pen.clock(ix, iy, parts, "black", size, BLACK)
    y2 = iy + cap_height(size) + max(10, ih * 0.06)
    chip_font = fonts("black", 24 if ih > 150 else 19)
    name = weekday if iw > 300 else weekday[:3]
    chip_h = cap_height(chip_font.size) + 14
    chip_w = _chip(draw, ix, y2, name, chip_font, 12, chip_h)
    date_font = fonts("bold", 26 if ih > 150 else 20)
    date = f"{render_time.day} {month if iw > 300 else month[:3]}"
    draw.text(
        (ix + chip_w + 10, y2 + chip_h / 2 + cap_height(date_font.size) / 2),
        date,
        font=date_font,
        fill=BLACK,
        anchor="ls",
    )


def _fit_clock(pen: Pen, parts, max_width: float, max_height: float) -> int:
    """The largest digit size at which digits plus the small AM or PM fit."""
    for size in range(240, 10, -1):
        if (
            pen.clock_width(parts, "black", size) <= max_width
            and cap_height(size) <= max_height
        ):
            return size
    return 11


def _top(draw, x, y, text, font) -> None:
    """Draw ``text`` with the top of its digits and capitals at ``y``."""
    draw.text((x, y + cap_height(font.size)), text, font=font, fill=BLACK, anchor="ls")


def _chip(draw, x, y, text, font, pad, height) -> int:
    """A black rounded label with white text. ``y`` is its top; returns its width."""
    width = int(draw.textlength(text, font=font)) + 2 * pad
    draw.rounded_rectangle(
        [x, y, x + width - 1, y + height - 1], height // 2, fill=BLACK
    )
    draw.text(
        (x + width / 2, y + height / 2 + cap_height(font.size) / 2),
        text,
        font=font,
        fill=WHITE,
        anchor="ms",
    )
    return width


def time_look(view: BlockView, slot: Slot, context: RenderContext) -> Look:
    return Look(band=T("band_time"))


BLOCK_LOOKS: dict[str, Callable[..., Look]] = {"time": time_look, **_LOOKS}

#: One renderer per block type: the time block here, the rest in ``blocks/``.
BLOCK_RENDERERS: dict[str, Renderer] = {"time": time_block, **_LOOK_RENDERERS}
