"""The board screen: a white canvas of outlined tiles, one per slot.

``render_board`` draws every filled slot of a board with the renderer
registered for its block type in ``BLOCK_RENDERERS``. Only the time block has
a real look here; every other block type uses ``placeholder_block`` (tile
outline, header with the block's name, "No look yet") until its look lands.

Look conventions (see the approved mockup): rounded tiles with a 3 px black
outline and a header band, wide Inter Black numerals, black on white. A block
whose data is missing or stale keeps the same tile under a yellow header strip
("Garage: stale"), so a dead source never blanks a tile. Everything is drawn in
the six pure colors and snapped at the end, so every pixel is one of them.

The time block shows the render time floored to 15 minutes under an "As of"
header, never a live clock: a frame that redraws every few minutes must not
pretend to be a clock.

A renderer that raises is replaced by the stale look of that tile; the board
always renders.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, tzinfo

from PIL import Image, ImageDraw, ImageFont

from nightstand.boards.layouts import PANEL_SIZE, SLOTS, Slot
from nightstand.boards.shown import ShownValue, floor_time
from nightstand.palette import PURE, to_six_colors
from nightstand.sources.boarddata import BlockDoc
from nightstand.sources.framecontrol import Board, BoardSlot
from nightstand.sources.weather import Forecast
from nightstand.text import Weight, clock_time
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


@dataclass(frozen=True)
class RenderContext:
    now: datetime
    tz: tzinfo | None
    fonts: FontLoader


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
    return to_six_colors(canvas)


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
    tile = draw_tile(draw, slot, TITLES.get(block, block), view.stale, context.fonts)
    renderer = BLOCK_RENDERERS.get(block, placeholder_block)
    try:
        renderer(draw, tile, view, context)
    except Exception:  # a renderer must never stop the board
        # Never log the exception text: it could carry a title from the data.
        logger.warning("%s block failed to render; drawing its stale look", block)
        draw_tile(draw, slot, TITLES.get(block, block), True, context.fonts)


def draw_tile(
    draw: ImageDraw.ImageDraw,
    slot: Slot,
    title: str,
    stale: bool,
    fonts: FontLoader = bundled_font,
) -> Tile:
    """Draw the outlined tile with its header band, and return its inner box."""
    x, y, w, h = slot.x, slot.y, slot.w, slot.h
    band = 28 if h >= 140 else 24
    radius = 14
    draw.rounded_rectangle([x, y, x + w - 1, y + h - 1], radius, fill=WHITE)
    fill, ink, label = (
        (YELLOW, BLACK, f"{title}: stale") if stale else (BLACK, WHITE, title)
    )
    draw.rounded_rectangle(
        [x, y, x + w - 1, y + band],
        radius,
        fill=fill,
        corners=(True, True, False, False),
    )
    draw.rounded_rectangle([x, y, x + w - 1, y + h - 1], radius, outline=BLACK, width=3)
    label_font = fit_font(
        draw, label, "bold", w - 24, 99, fonts, high=19 if h < 400 else 21, low=12
    )
    draw.text(
        (x + 13, y + band / 2 + cap_height(label_font.size) / 2 + 1),
        label,
        font=label_font,
        fill=ink,
        anchor="ls",
    )
    return Tile(slot, x + 13, y + band + 9, w - 26, h - band - 18)


def cap_height(size: int) -> int:
    """Pixel height of Inter's capitals and digits at ``size``."""
    return int(round(size * 0.73))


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
    clock = clock_time(render_time)
    weekday = WEEKDAYS[render_time.weekday()]
    month = MONTHS[render_time.month - 1]
    ix, iy, iw, ih = tile.ix, tile.iy, tile.iw, tile.ih
    fonts = context.fonts
    horizontal = tile.slot.w > 1.5 * tile.slot.h
    if horizontal:
        big = fit_font(draw, clock, "black", iw * 0.52, ih * 0.92, fonts)
        _top(draw, ix, iy + (ih - cap_height(big.size)) / 2, clock, big)
        rx = ix + iw * 0.58
        chip_font = fit_font(draw, weekday, "black", iw * 0.4, ih * 0.3, fonts, 40)
        chip_h = cap_height(chip_font.size) + 16
        _chip(draw, rx, iy + ih * 0.06, weekday, chip_font, 12, chip_h)
        date = f"{render_time.day} {month if iw > 500 else month[:3]}"
        date_font = fit_font(draw, date, "bold", iw * 0.4, ih * 0.3, fonts, 40, 20)
        _top(draw, rx + 2, iy + ih * 0.06 + chip_h + max(8, ih * 0.08), date, date_font)
        return
    big = fit_font(draw, clock, "black", iw, ih * (0.62 if ih > 150 else 0.6), fonts)
    _top(draw, ix, iy, clock, big)
    y2 = iy + cap_height(big.size) + max(10, ih * 0.06)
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


#: One renderer per block type. The look PR replaces the placeholders.
BLOCK_RENDERERS: dict[str, Renderer] = {
    "time": time_block,
    "weather": placeholder_block,
    "temp": placeholder_block,
    "calendar": placeholder_block,
    "garage": placeholder_block,
    "litter": placeholder_block,
    "printer": placeholder_block,
    "claude": placeholder_block,
}
