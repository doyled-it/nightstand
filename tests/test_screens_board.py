"""The board screen: goldens per layout, six colors, never raises."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from PIL import Image

from nightstand.boards.layouts import SLOTS
from nightstand.boards.spec import LAYOUTS
from nightstand.palette import PURE
from nightstand.screens import board as board_screen
from nightstand.screens.board import BLOCK_RENDERERS, BlockView, render_board
from nightstand.sources.boarddata import BlockDoc
from nightstand.sources.framecontrol import Board, BoardSlot

LA = ZoneInfo("America/Los_Angeles")
NOW = datetime(2026, 11, 30, 9, 43, 12, tzinfo=LA)  # a Monday; shows 9:30
# The renders use the bundled Inter at large sizes, and on this machine they match
# their goldens exactly (0 pixels). 0.05 percent (192 of 384000 pixels) leaves
# room for arm64 vs x86_64 glyph-edge noise and nothing more: a wrong time digit
# differs by 0.19 to 0.93 percent and a missing stale strip by over 1 percent, so
# neither can hide in it (see the two tests that pin that below). If CI on x86_64
# shows noise above this, raise it only as far as the measured number.
TOLERANCE = 0.0005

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
    return [
        BlockView(s.block, s.options, None, ("time",), index in stale)
        for index, s in enumerate(board.slots)
    ]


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


def test_every_block_type_has_a_renderer_and_only_time_has_a_look():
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
    for block, renderer in BLOCK_RENDERERS.items():
        assert (renderer is board_screen.time_block) == (block == "time")
        if block != "time":
            assert renderer is board_screen.placeholder_block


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


def test_a_wrong_hour_digit_fails_the_golden(assert_golden):
    board = a_board("dense")
    wrong = render_board(board, "dense", views(board), NOW.replace(hour=8), tz=LA)
    with pytest.raises(AssertionError):
        assert_golden(wrong, "board_dense.png", tolerance=TOLERANCE)


def test_a_missing_stale_strip_fails_the_golden(assert_golden):
    board = a_board("dense", time_at=1)
    missing = render_board(board, "dense", views(board, stale={0}), NOW, tz=LA)
    with pytest.raises(AssertionError):
        assert_golden(missing, "board_dense_stale.png", tolerance=TOLERANCE)
