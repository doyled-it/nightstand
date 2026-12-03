"""A calendar with no calendars added reads as live and empty, not stale."""

from __future__ import annotations

from datetime import timedelta

import pytest
from PIL import ImageDraw

from blocksamples import LA, NOW, SLOT_CASES, calendar_data
from nightstand.boards import shown
from nightstand.boards.redraw import BoardDrawn, plan_board_redraw
from nightstand.screens.board import BlockView, render_slot
from nightstand.sources.boarddata import BlockDoc

EMPTY = {"calendars": [], "events": []}


def empty_doc(data=None):
    # The hub publishes as_of null while no calendar is linked.
    data = EMPTY if data is None else data
    return BlockDoc(as_of=None, stale_after_s=1800, data=data)


def empty_view(slot):
    doc = empty_doc()
    value = shown.shown_value(
        "calendar", {}, doc, NOW, tz=LA, rect_size=(slot.w, slot.h)
    )
    return BlockView("calendar", {}, doc, value, value[0] == "stale")


def tile(size):
    slot = SLOT_CASES[size]
    shot = render_slot(slot, "calendar", {}, empty_view(slot), NOW, tz=LA)
    return shot.crop(slot.box)


def test_no_calendars_is_a_distinct_live_marker():
    value = shown.shown_value(
        "calendar", {}, empty_doc(), NOW, tz=LA, rect_size=(456, 456)
    )
    assert value == ("calendar-empty",)


@pytest.mark.parametrize(
    "data",
    [
        {"calendars": [], "events": []},
        {"calendars": []},
        {"calendars": [], "events": [{"junk": 1}]},
    ],
)
def test_calendars_empty_list_is_live_whatever_the_events(data):
    value = shown.shown_value(
        "calendar", {}, empty_doc(data), NOW, tz=LA, rect_size=(456, 456)
    )
    assert value == ("calendar-empty",)


def test_a_missing_or_null_data_stays_stale():
    for doc in (
        BlockDoc(None, 1800, None),
        BlockDoc(None, 1800, {"events": []}),
        BlockDoc(None, 1800, {"calendars": None}),
    ):
        value = shown.shown_value(
            "calendar", {}, doc, NOW, tz=LA, rect_size=(456, 456)
        )
        assert value[0] == "stale"


def test_a_calendar_with_calendars_but_no_events_keeps_its_old_look():
    doc = BlockDoc(
        NOW - timedelta(minutes=1),
        1800,
        {
            "calendars": [{"id": "cal-1", "color": "#3b7dd8", "stale": False}],
            "events": [],
        },
    )
    value = shown.shown_value("calendar", {}, doc, NOW, tz=LA, rect_size=(456, 456))
    assert value[0] == "calendar"


@pytest.mark.parametrize("size", ["large-456", "wide"])
def test_the_tile_has_a_normal_header_and_says_no_calendars_yet(size, monkeypatch):
    drawn: list[str] = []
    original = ImageDraw.ImageDraw.text

    def record(self, xy, text, *args, **kwargs):
        drawn.append(text)
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", record)
    tile(size)
    joined = " ".join(drawn)
    assert "No calendars yet" in joined
    assert "stale" not in joined
    assert "No data" not in joined
    assert "Today" in joined


@pytest.mark.parametrize("size", ["large-456", "wide"])
def test_the_tile_has_no_yellow_strip(size):
    img = tile(size).convert("RGB")
    assert (255, 255, 0) not in {c for _, c in img.getcolors(1 << 20)}


def test_the_first_calendar_redraws_the_tile():
    slot = SLOT_CASES["large-456"]
    before = shown.shown_value(
        "calendar", {}, empty_doc(), NOW, tz=LA, rect_size=(slot.w, slot.h)
    )
    added = BlockDoc(NOW, 1800, calendar_data())
    after = shown.shown_value(
        "calendar", {}, added, NOW, tz=LA, rect_size=(slot.w, slot.h)
    )
    assert before != after
    key = ("board", "b", ("window", "s", 1))
    drawn = BoardDrawn(key, "one-big-four", {0: before}, NOW, NOW)
    plan = plan_board_redraw(
        key=drawn.key, layout="one-big-four", values={0: after}, drawn=drawn,
        now=NOW + timedelta(minutes=6), gap_minutes=5, last_push=NOW,
    )
    assert plan[0] in ("region", "full")


@pytest.mark.parametrize("size", ["large-456", "wide"])
def test_golden(size, assert_golden):
    assert_golden(tile(size), f"block_calendar_nocalendars_{size}.png", 0.03)
