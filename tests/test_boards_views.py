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
from nightstand.screens.board import BlockView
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


def pre_move_board_views(board, now, tz, board_data, forecast, forecast_at, previous):
    """A verbatim copy of ``app._board_views`` as it was before the move."""
    values = {shown.MARKER_SLOT: ("marker", False)}
    views = []
    events = set()
    for index, slot in enumerate(SLOTS[board.layout]):
        filled = board.slots[index]
        if filled is None:
            views.append(None)
            continue
        doc = boarddata.block_for(board_data, filled.block)
        value = shown.shown_value(
            filled.block,
            filled.options,
            doc,
            now,
            tz=tz,
            rect_size=(slot.w, slot.h),
            forecast=forecast,
            forecast_at=forecast_at,
        )
        values[index] = value
        if previous is not None and doc is not None:
            event = shown.urgent_event(
                filled.block, previous.get(index), value, doc.data, doc.as_of
            )
            if event is not None:
                events.add(event)
        if previous is not None and filled.block == "weather":
            if shown.weather_event(previous.get(index), value):
                events.add("weather")
        views.append(
            BlockView(
                filled.block,
                filled.options,
                doc,
                value,
                value[0] == "stale",
                forecast if filled.block == "weather" else None,
            )
        )
    return values, views, events


@pytest.mark.parametrize("layout", sorted(LAYOUTS))
def test_frame_path_equals_the_pre_move_loop(layout):
    board = filled_board(layout, skip=1)
    data, fc = board_data(), forecast()
    expected = pre_move_board_views(board, NOW, LA, data, fc, NOW, None)
    values, views, events = app._board_views(
        board, NOW, LA, data, fc, NOW, Health(), None
    )
    assert values.pop(shown.MARKER_SLOT) == ("marker", False)
    assert expected[0].pop(shown.MARKER_SLOT) == ("marker", False)
    assert (values, views, events) == expected
    assert len(views) == len(SLOTS[layout])


def small_board() -> Board:
    names = ("weather", "garage", "printer", "time", "temp", None)
    slots = tuple(BoardSlot(n, {}) if n else None for n in names)
    return Board(id="b", name="b", layout="six", slots=slots)


def small_data(**over) -> BoardData:
    blocks = {}
    for name, key in (("garage", "garage"), ("printer", "printer"), ("temp", "indoor")):
        blocks[key] = BlockDoc(
            as_of=NOW - timedelta(minutes=1),
            stale_after_s=600,
            data=doc_for(name, NOW, **over.get(name, {})),
        )
    return BoardData(blocks=blocks)


def test_build_views_pins_the_shown_values_and_views_of_a_fixed_board():
    values, views = build_views(
        small_board(), NOW, LA, small_data(), forecast(), NOW
    )
    assert values == {
        0: ("weather", 41, "Light rain", 46, 38, False),
        1: ("garage", "closed", False, False, True),
        2: ("printer", "printing", 30, 165, None, True, None, False),
        3: ("time", "2026-11-30", 9, 30),
        4: ("temp", 68, 74, "heat"),
    }
    assert [v and (v.block, v.stale, v.doc is not None, v.forecast is not None)
            for v in views] == [
        ("weather", False, False, True),
        ("garage", False, True, False),
        ("printer", False, True, False),
        ("time", False, False, False),
        ("temp", False, True, False),
        None,
    ]
    assert [v and v.value for v in views] == [values.get(i) for i in range(6)]


def test_frame_path_raises_garage_printer_and_weather_events():
    board = small_board()
    before, _ = build_views(board, NOW, LA, small_data(), forecast(), NOW)
    previous = dict(before)
    previous[0] = ("stale", None)  # the forecast had not arrived yet
    data = small_data(
        garage={"state": "opening", "since": "S1"},
        printer={"state": "failed", "urgent": "print_failed", "failed_at": "F1"},
    )
    values, views, events = app._board_views(
        board, NOW, LA, data, forecast(), NOW, Health(), previous
    )
    assert events == {"garage:S1", "printer:F1", "weather"}
    old_values, old_views, old_events = pre_move_board_views(
        board, NOW, LA, data, forecast(), NOW, previous
    )
    old_values[shown.MARKER_SLOT] = values[shown.MARKER_SLOT]
    assert (values, views, events) == (old_values, old_views, old_events)


def test_frame_path_raises_no_events_without_a_previous_draw():
    board = small_board()
    data = small_data(garage={"state": "opening", "since": "S1"})
    _, _, events = app._board_views(
        board, NOW, LA, data, forecast(), NOW, Health(), None
    )
    assert events == set()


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
