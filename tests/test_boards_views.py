"""``boards.views.build_views``: the pure slot view builder the frame loop and
the hub preview share. It must equal what the frame path produced before the
move."""

from __future__ import annotations

from datetime import timedelta

import pytest

from blocksamples import LA, NOW, doc_for, forecast
from nightstand import app
from nightstand.boards import shown
from nightstand.boards.layouts import SLOTS
from nightstand.boards.spec import BLOCKS, LAYOUTS, block_fits
from nightstand.boards.views import build_views
from nightstand.models import Health
from nightstand.sources import boarddata
from nightstand.sources.boarddata import BlockDoc, BoardData
from nightstand.sources.framecontrol import Board, BoardSlot

FILE_KEYS = {"temp": "indoor"}


def board_data() -> BoardData:
    blocks = {}
    for name in ("calendar", "temp", "garage", "litter", "printer", "claude"):
        blocks[FILE_KEYS.get(name, name)] = BlockDoc(
            as_of=NOW - timedelta(minutes=1),
            stale_after_s=600,
            data=doc_for(name, NOW),
        )
    return BoardData(blocks=blocks)


def filled_board(layout: str, skip: int | None = None) -> Board:
    names = [b for b in BLOCKS]
    slots = []
    for i, size in enumerate(LAYOUTS[layout]):
        if i == skip:
            slots.append(None)
            continue
        fitting = [b for b in names if block_fits(b, size)]
        slots.append(BoardSlot(fitting[i % len(fitting)], {}))
    return Board(id="b", name="b", layout=layout, slots=tuple(slots))


@pytest.mark.parametrize("layout", sorted(LAYOUTS))
def test_build_views_matches_frame_path(layout):
    board = filled_board(layout, skip=1)
    data, fc = board_data(), forecast()
    old_values, old_views, _ = app._board_views(
        board, NOW, LA, data, fc, NOW, Health(), None
    )
    old_values.pop(shown.MARKER_SLOT)
    values, views = build_views(board, NOW, LA, data, fc, NOW)
    assert values == old_values
    assert views == old_views
    assert len(views) == len(SLOTS[layout])


def test_build_views_empty_slot_is_none():
    board = filled_board("six", skip=2)
    values, views = build_views(board, NOW, LA, board_data(), None, None)
    assert views[2] is None
    assert 2 not in values


def test_build_views_weather_gets_forecast_only_for_weather():
    slots = (BoardSlot("weather", {}), BoardSlot("time", {})) + (None,) * 4
    board = Board(id="b", name="b", layout="six", slots=slots)
    fc = forecast()
    _, views = build_views(board, NOW, LA, None, fc, NOW)
    assert views[0].forecast is fc
    assert views[1].forecast is None
    assert boarddata.block_for(None, "weather") is None
