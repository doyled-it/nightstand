"""Invented documents and views for the block renderer tests and sample renders.

Everything here is made up ("Planning sync", "Dentist"): no real event, name or
location. ``view`` builds a ``BlockView`` the way the app does, through
``shown_value``, so a test exercises the same reduction the planner compares.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from nightstand.boards.layouts import SLOTS
from nightstand.boards.shown import shown_value
from nightstand.screens.board import BlockView
from nightstand.sources.boarddata import BlockDoc
from nightstand.sources.framecontrol import Board, BoardSlot
from nightstand.sources.weather import Forecast

LA = ZoneInfo("America/Los_Angeles")
NOW = datetime(2026, 11, 30, 9, 43, 12, tzinfo=LA)  # a Monday


def iso(when: datetime) -> str:
    return when.isoformat()


def calendar_data(now: datetime = NOW) -> dict:
    def at(h, m=0):
        return now.replace(hour=h, minute=m, second=0, microsecond=0)

    def ev(start, end, title, cal):
        return {
            "calendar": cal,
            "start": iso(start),
            "end": iso(end),
            "title": title,
            "all_day": False,
        }

    return {
        "calendars": [
            {"id": "cal-1", "color": "#3b7dd8", "stale": False},
            {"id": "cal-2", "color": "#3fa05b", "stale": False},
            {"id": "cal-3", "color": "#f0705a", "stale": False},
            {"id": "cal-4", "color": "#9a4fb8", "stale": False},
        ],
        "events": [
            {
                "calendar": "cal-2",
                "start": iso(at(0)),
                "end": iso(at(0) + timedelta(days=1)),
                "title": "Trash day",
                "all_day": True,
            },
            ev(at(9, 30), at(10, 15), "Planning sync", "cal-1"),
            ev(at(9, 50), at(10, 20), "Standup", "cal-1"),
            ev(at(11), at(11, 45), "Dentist", "cal-2"),
            ev(at(13, 30), at(14, 30), "Design review", "cal-1"),
            ev(at(15), at(15, 20), "Parcel pickup", "cal-2"),
            ev(at(17, 30), at(19), "Dinner at home", "cal-3"),
            ev(at(19, 30), at(20, 30), "Piano lesson", "cal-4"),
        ],
    }


def doc_for(block: str, now: datetime = NOW, **over) -> dict:
    """The invented ``data`` of a board block, with ``over`` replacing keys."""
    stamp = iso(now - timedelta(minutes=45))
    data = {
        "calendar": calendar_data(now),
        "temp": {"temp_f": 68.2, "target_f": 74.0, "mode": "heat"},
        "garage": {
            "state": "closed",
            "obstruction": False,
            "lockout": False,
            "link_up": True,
        },
        "litter": {
            "online": True,
            "state": "ready",
            "state_text": "Ready",
            "drawer_percent": 42,
            "drawer_full": False,
            "litter_percent": 80,
        },
        "printer": {
            "state": "printing",
            "percent": 34,
            "minutes_left": 170,
            "name": "Phone stand v2",
            "online": True,
            "urgent": None,
            "finished_at": stamp,
            "failed_at": stamp,
        },
        "claude": {
            "limits": [
                {
                    "id": "five_hour",
                    "label": "5 hours",
                    "percent": 62,
                    "resets_at": iso(now.replace(hour=12, minute=10)),
                },
                {
                    "id": "weekly",
                    "label": "Week",
                    "percent": 35,
                    "resets_at": iso(
                        (now + timedelta(days=3)).replace(hour=8, minute=0)
                    ),
                },
            ]
        },
    }[block]
    data = dict(data)
    data.update(over)
    return data


def forecast(description="Light rain", now_temp=41, high=46, low=38) -> Forecast:
    return Forecast(
        now_temp=now_temp,
        description=description,
        high=high,
        low=low,
        hours=(),
        sunrise=None,
        sunset=None,
        uv_peak=0,
        uv_peak_time=None,
    )


def view(
    block: str,
    slot,
    *,
    now: datetime = NOW,
    data: dict | None = None,
    options: dict | None = None,
    as_of: datetime | None = None,
    fc: Forecast | None = None,
    stale_after_s: int = 600,
) -> BlockView:
    """A ``BlockView`` for ``block`` in ``slot``, reduced like the app does."""
    options = options or {}
    if block == "time":
        return BlockView(
            block,
            options,
            None,
            shown_value(block, options, None, now, tz=LA, rect_size=(slot.w, slot.h)),
            False,
        )
    if block == "weather":
        fc = fc or forecast()
        value = shown_value(
            block,
            options,
            None,
            now,
            tz=LA,
            rect_size=(slot.w, slot.h),
            forecast=fc,
            forecast_at=as_of or now,
        )
        return BlockView(block, options, None, value, value[0] == "stale", fc)
    doc = BlockDoc(
        as_of=as_of or (now - timedelta(minutes=1)),
        stale_after_s=stale_after_s,
        data=data if data is not None else doc_for(block, now),
    )
    value = shown_value(block, options, doc, now, tz=LA, rect_size=(slot.w, slot.h))
    return BlockView(block, options, doc, value, doc.is_stale(now))


def board_of(layout: str, blocks: list[str]) -> Board:
    slots = tuple(BoardSlot(b, {}) for b in blocks)
    return Board(id=layout, name=layout, layout=layout, slots=slots)


def full_board(layout: str, blocks: list[str], now: datetime = NOW, **kw):
    """``(board, views)`` for ``blocks`` in the slots of ``layout``."""
    board = board_of(layout, blocks)
    views = [
        view(b, s, now=now, **kw) for b, s in zip(blocks, SLOTS[layout], strict=True)
    ]
    return board, views


#: Every slot shape a block can occupy, as a real slot of a real layout.
SLOT_CASES = {
    "large-456": SLOTS["one-big-four"][0],
    "large-352": SLOTS["dense"][0],
    "large-776": SLOTS["focus"][0],
    "wide": SLOTS["two-wide-four"][0],
    "small-185x144": SLOTS["focus"][1],
    "small-185x132": SLOTS["two-wide-four"][2],
    "small-200x144": SLOTS["dense"][1],
    "small-250x222": SLOTS["six"][0],
    "small-308x105": SLOTS["one-big-four"][1],
}


def sizes_for(block: str) -> list[str]:
    """The slot cases whose spec size the block fits."""
    from nightstand.boards.spec import block_fits

    return [n for n, s in SLOT_CASES.items() if block_fits(block, s.size)]
