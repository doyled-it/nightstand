"""The board screen: goldens per layout, six colors, never raises."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from PIL import Image

from blocksamples import view as sample_view
from nightstand.boards.layouts import SLOTS
from nightstand.boards.spec import LAYOUTS
from nightstand.palette import PURE
from nightstand.screens import board as board_screen
from nightstand.screens.board import BLOCK_RENDERERS, BlockView, render_board
from nightstand.sources.boarddata import BlockDoc
from nightstand.sources.framecontrol import Board, BoardSlot

LA = ZoneInfo("America/Los_Angeles")
NOW = datetime(2026, 11, 30, 9, 43, 12, tzinfo=LA)  # a Monday; shows 9:30
# FreeType anti-aliases glyph edges differently on arm64 and x86_64. The board
# goldens are as edge-dense as the now-playing screen (about 5 to 6 percent of
# pixels sit on a colour edge); CI on x86_64 measured 0.88 to 1.66 percent against
# goldens made on arm64. 0.03 is the repo's GLYPH_HEAVY_TOLERANCE. A tolerance this
# loose cannot see a wrong hour, so the guards at the end of this file do not
# depend on it: exact strings through a text spy, and exact pixels in flat colour.
TOLERANCE = 0.03

# One block per slot index, each fitting its size in every layout.
BLOCKS_BY_SIZE = {
    "large": "time",
    "wide": "time",
    "small": None,
}
FILL = ["calendar", "time", "weather", "temp", "garage", "litter", "printer", "claude"]


def a_board(layout: str, time_at: int = 0) -> Board:
    """A board whose slot ``time_at`` is the time block and the rest placeholders."""
    slots = []
    for index, size in enumerate(LAYOUTS[layout]):
        if index == time_at:
            block = "time"
        else:
            options = [
                b
                for b in (
                    "weather",
                    "temp",
                    "garage",
                    "litter",
                    "printer",
                    "claude",
                    "calendar",
                )
                if size != "small" or b != "calendar"
            ]
            block = options[index % len(options)]
        slots.append(BoardSlot(block, {}))
    return Board(id=layout, name=layout, layout=layout, slots=tuple(slots))


def views(board: Board, stale: set[int] = frozenset()):
    """Real views through the reducers: stale ones have a doc from hours ago."""
    out = []
    for index, (board_slot, slot) in enumerate(
        zip(board.slots, SLOTS[board.layout], strict=True)
    ):
        old = NOW - timedelta(hours=3) if index in stale else None
        out.append(sample_view(board_slot.block, slot, now=NOW, as_of=old))
    return out


def panel_colors(img: Image.Image) -> set[tuple[int, int, int]]:
    return {color for _, color in img.convert("RGB").getcolors(maxcolors=1000)}


@pytest.mark.parametrize("layout", sorted(LAYOUTS))
def test_each_layout_matches_its_golden(layout, assert_golden):
    board = a_board(layout)
    image = render_board(board, layout, views(board), NOW, tz=LA)
    assert image.size == (800, 480)
    assert_golden(image, f"board_{layout}.png", tolerance=TOLERANCE)


def test_a_stale_tile_golden(assert_golden):
    board = a_board("dense", time_at=1)
    image = render_board(board, "dense", views(board, stale={0, 3}), NOW, tz=LA)
    assert_golden(image, "board_dense_stale.png", tolerance=TOLERANCE)


@pytest.mark.parametrize("layout", sorted(LAYOUTS))
def test_every_pixel_is_one_of_the_six_colors(layout):
    board = a_board(layout)
    image = render_board(board, layout, views(board, stale={1}), NOW, tz=LA)
    assert panel_colors(image) <= set(PURE.values())


def test_every_block_type_has_its_own_renderer_and_look():
    assert set(BLOCK_RENDERERS) == {
        "time",
        "weather",
        "temp",
        "calendar",
        "garage",
        "litter",
        "printer",
        "claude",
    }
    for renderer in BLOCK_RENDERERS.values():
        assert renderer is not board_screen.placeholder_block
    assert set(board_screen.BLOCK_LOOKS) == set(BLOCK_RENDERERS)


def test_missing_views_draw_the_stale_look_and_never_raise():
    board = a_board("dense")
    image = render_board(board, "dense", [None] * 7, NOW, tz=LA)
    assert image.size == (800, 480)
    # The yellow stale strip is on the page for the non-time tiles.
    assert PURE["yellow"] in panel_colors(image)


def test_null_data_views_never_raise():
    board = a_board("six")
    empty = BlockDoc(as_of=None, stale_after_s=300, data=None)
    views_ = [
        BlockView(s.block, s.options, empty, ("stale", None), True) for s in board.slots
    ]
    render_board(board, "six", views_, NOW, tz=LA)


def test_a_failing_renderer_falls_back_to_the_stale_look(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("Planning sync with Dr Smith")

    monkeypatch.setitem(BLOCK_RENDERERS, "weather", boom)
    board = a_board("six", time_at=1)
    image = render_board(board, "six", views(board), NOW, tz=LA)
    assert PURE["yellow"] in panel_colors(image)


def test_a_failing_renderer_never_logs_its_message(monkeypatch, caplog):
    def boom(*args, **kwargs):
        raise RuntimeError("Planning sync with Dr Smith")

    monkeypatch.setitem(BLOCK_RENDERERS, "weather", boom)
    board = a_board("six", time_at=1)
    render_board(board, "six", views(board), NOW, tz=LA)
    assert "Planning" not in caplog.text


def test_empty_slots_draw_nothing():
    board = Board("e", "E", "six", (None,) * 6)
    image = render_board(board, "six", [None] * 6, NOW, tz=LA)
    assert panel_colors(image) == {PURE["white"]}


def test_the_time_shown_is_the_render_time_floored_to_fifteen_minutes():
    board = a_board("focus")
    a = render_board(
        board, "focus", views(board), NOW.replace(minute=44, second=59), tz=LA
    )
    b = render_board(
        board, "focus", views(board), NOW.replace(minute=30, second=0), tz=LA
    )
    c = render_board(board, "focus", views(board), NOW.replace(minute=45), tz=LA)
    assert a.tobytes() == b.tobytes()
    assert a.tobytes() != c.tobytes()


def test_tiles_stay_inside_their_slots():
    board = a_board("dense")
    image = render_board(board, "dense", views(board), NOW, tz=LA)
    inside = Image.new("1", image.size, 0)
    for slot in SLOTS["dense"]:
        inside.paste(1, slot.box)
    for x, y in [(0, 0), (799, 479), (370, 5), (581, 200)]:
        assert not inside.getpixel((x, y))
        assert image.convert("RGB").getpixel((x, y)) == PURE["white"]


# --- platform-immune guards (no pixel percentage, no tolerance) ----------------


def _spy(monkeypatch):
    """Record every string drawn, in order."""
    from PIL import ImageDraw

    drawn: list[str] = []
    original = ImageDraw.ImageDraw.text

    def spy(self, xy, text, *args, **kwargs):
        drawn.append(text)
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", spy)
    return drawn


def test_the_time_tile_draws_the_floored_time_and_date(monkeypatch):
    board = a_board("focus")
    drawn = _spy(monkeypatch)
    render_board(board, "focus", views(board), NOW, tz=LA)
    assert "As of" in drawn
    assert "9:30" in drawn and "AM" in drawn  # 9:43 floored to the quarter hour
    assert "Monday" in drawn
    assert "30 November" in drawn


def test_a_wrong_hour_changes_the_drawn_string_and_the_time_tile_pixels(monkeypatch):
    board = a_board("focus")
    drawn = _spy(monkeypatch)
    right = render_board(board, "focus", views(board), NOW, tz=LA)
    wrong = render_board(board, "focus", views(board), NOW.replace(hour=8), tz=LA)
    assert drawn.count("9:30") == 1 and drawn.count("8:30") == 1
    slot = SLOTS["focus"][0]
    box = (slot.x, slot.y + 30, slot.x + 400, slot.y + slot.h)  # below the header
    diff = sum(
        a != b
        for a, b in zip(
            right.crop(box).tobytes(), wrong.crop(box).tobytes(), strict=True
        )
    )
    assert diff > 300  # holds on any platform: a whole digit moved


def test_the_stale_strip_is_flat_yellow_with_its_text_and_a_live_band_is_black(
    monkeypatch,
):
    board = a_board("dense", time_at=1)
    drawn = _spy(monkeypatch)
    image = render_board(board, "dense", views(board, stale={0, 3}), NOW, tz=LA)
    for index in (0, 3):
        title = board_screen.TITLES[board.slots[index].block]
        # the longest label that fits the tile; never the bare title for these
        assert any(t.startswith(f"{title}: ") and "6:43 AM" in t for t in drawn) or (
            f"{title}: stale" in drawn
        )
    rgb = image.convert("RGB")
    for index, stale in ((0, True), (3, True), (2, False), (4, False)):
        slot = SLOTS["dense"][index]
        # A patch in the header band above the label glyphs. A stale band is flat
        # yellow; a live band is a tint, which is a dither, never one flat color.
        patch = rgb.crop(
            (slot.x + 30, slot.y + 3, slot.x + 50, slot.y + 5)
        )
        colors = {c for _, c in patch.getcolors()}
        assert (colors == {PURE["yellow"]}) == stale, index
    assert not any("stale" in text for text in _only_live(board, monkeypatch))


def _only_live(board, monkeypatch):
    drawn = _spy(monkeypatch)
    render_board(board, "dense", views(board), NOW, tz=LA)
    return drawn
