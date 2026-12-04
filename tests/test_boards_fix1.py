"""Fix round 1: the reviewer's simulation cases for PR 68."""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from nightstand.boards import redraw, shown
from nightstand.boards.redraw import BoardDrawn, plan_board_redraw
from nightstand.sources import boarddata
from nightstand.sources.boarddata import BlockDoc

LA = ZoneInfo("America/Los_Angeles")
NOW = datetime(2026, 11, 30, 9, 40, tzinfo=LA)


def doc(data, age_s=30, stale_after_s=600, as_of="auto"):
    stamp = NOW - timedelta(seconds=age_s) if as_of == "auto" else as_of
    return BlockDoc(as_of=stamp, stale_after_s=stale_after_s, data=data)


def value(block, d, now=NOW, options=None, rect=(200, 144)):
    return shown.shown_value(block, options or {}, d, now, tz=LA, rect_size=rect)


# --- numbers are total ----------------------------------------------------------


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf, 10**400, 1e300])
def test_num_rejects_non_finite_and_absurd_values(bad):
    assert boarddata.num({"a": bad}, "a") is None


def test_every_numeric_field_survives_nan_and_infinity():
    bad = json.loads('{"x": NaN, "y": Infinity, "z": -Infinity}')
    for token in bad.values():
        for block, data in {
            "temp": {"temp_f": token, "target_f": token},
            "litter": {
                "drawer_percent": token,
                "litter_percent": token,
                "state": "ready",
            },
            "printer": {"state": "printing", "percent": token, "minutes_left": token},
            "claude": {
                "limits": [
                    {
                        "id": "five_hour",
                        "percent": token,
                        "resets_at": "2026-11-30T12:10:00-08:00",
                    }
                ]
            },
            "garage": {"state": "open", "position": token},
        }.items():
            assert value(block, doc(data))  # does not raise


def test_a_huge_int_does_not_overflow_a_reducer():
    big = {"state": "printing", "percent": 10**400, "minutes_left": 10**400}
    assert value("printer", doc(big))


def test_unhashable_calendar_options_are_ignored():
    d = doc({"calendars": [], "events": []})
    assert value(
        "calendar", d, options={"calendars": [[1], {"a": 1}, "cal-1"]}, rect=(776, 150)
    )


def test_out_of_range_event_stamps_do_not_raise():
    events = [
        {
            "calendar": "c",
            "start": "0001-01-01T00:00:00+05:00",
            "end": "9999-12-31T23:59:59-05:00",
            "title": "x",
            "all_day": False,
        }
    ]
    assert value("calendar", doc({"calendars": [], "events": events}), rect=(776, 150))


def test_a_reducer_that_raises_falls_back_to_stale(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("x")

    monkeypatch.setitem(shown._REDUCERS, "garage", boom)
    assert value("garage", doc({"state": "open"})) == ("stale", None)


# --- stale values ---------------------------------------------------------------


def test_null_data_with_a_moving_as_of_is_one_steady_value():
    a = value("printer", doc(None, age_s=10))
    b = value("printer", doc(None, age_s=10), NOW + timedelta(minutes=7))
    moved = value(
        "printer",
        BlockDoc(NOW + timedelta(minutes=7), 300, None),
        NOW + timedelta(minutes=7),
    )
    assert a == b == moved == ("stale", None)


def test_stale_data_keeps_the_minute_of_the_last_good_data():
    v = value("garage", doc({"state": "open"}, age_s=1000, stale_after_s=300))
    assert v[0] == "stale" and v[1] is not None


# --- printer ---------------------------------------------------------------------


def printer(**over):
    base = {"state": "printing", "percent": 30, "minutes_left": 60, "urgent": None}
    base.update(over)
    return doc(base)


def fresh(data, now):
    return value("printer", BlockDoc(now, 600, data), now)


def test_a_finished_print_gets_an_age_bucket_so_its_text_does_not_freeze():
    fin = NOW - timedelta(minutes=20)

    def at(minutes_later):
        data = printer(state="finished", finished_at=fin.isoformat()).data
        return fresh(data, NOW + timedelta(minutes=minutes_later))

    assert at(0) == at(5)  # 20 and 25 minutes ago: the same 15 minute bucket
    assert at(0) != at(10)  # 30 minutes ago
    assert at(100) != at(190)  # hours later still moves
    day = NOW - timedelta(days=3)
    d3 = printer(state="finished", finished_at=day.isoformat()).data
    assert fresh(d3, NOW + timedelta(days=1)) != fresh(d3, NOW)


def test_a_failed_print_gets_an_age_bucket_too():
    failed = NOW - timedelta(minutes=5)
    d = printer(
        state="failed", failed_at=failed.isoformat(), urgent="print_failed"
    ).data
    assert fresh(d, NOW) != fresh(d, NOW + timedelta(minutes=20))


# --- claude schema ---------------------------------------------------------------


def claude(five=62, week=35, reset="2026-11-30T12:10:00-08:00", extra=()):
    limits = [
        {"id": "five_hour", "label": "5 hours", "percent": five, "resets_at": reset},
        {
            "id": "weekly",
            "label": "Week",
            "percent": week,
            "resets_at": "2026-12-04T08:00:00-08:00",
        },
        *extra,
    ]
    return doc({"limits": limits})


def test_claude_reducer_follows_the_pinned_schema():
    base = value("claude", claude())
    assert value("claude", claude(five=63)) != base  # the exact percent
    assert value("claude", claude(five=62)) == base
    assert value("claude", claude(week=40)) != base
    assert value("claude", claude(reset="2026-11-30T12:10:59-08:00")) == base
    assert value("claude", claude(reset="2026-11-30T12:11:00-08:00")) != base


def test_claude_ignores_unknown_ids_and_order():
    base = value("claude", claude())
    extra = {"id": "monthly", "label": "Month", "percent": 5, "resets_at": "x"}
    assert value("claude", claude(extra=(extra,))) == base
    swapped = doc({"limits": list(reversed(claude().data["limits"]))})
    assert value("claude", swapped) == base


def test_claude_missing_gauge_reads_as_no_data_and_bad_percent_too():
    only_week = doc({"limits": [claude().data["limits"][1]]})
    assert value("claude", only_week) != value("claude", claude())
    bad = value("claude", claude(five=101))
    assert bad == value("claude", doc({"limits": [claude().data["limits"][1]]}))
    assert value("claude", claude(five="62")) == bad


# --- urgent events ----------------------------------------------------------------


def pvalue(**over):
    return value("printer", printer(**over))


def test_printer_event_is_urgent_going_from_null_to_print_failed_between_fresh_values():
    before = pvalue()
    d = printer(state="failed", urgent="print_failed", failed_at="2026-11-30T09:39:00Z")
    after = value("printer", d)
    assert shown.urgent_event("printer", before, after, d.data) == (
        "printer:2026-11-30T09:39:00Z"
    )


def test_a_cancelled_print_is_never_urgent():
    d = printer(state="failed", urgent=None, failed_at="2026-11-30T09:39:00Z")
    assert shown.urgent_event("printer", pvalue(), value("printer", d), d.data) is None


def test_an_urgent_event_needs_a_fresh_new_value_and_something_drawn():
    d = printer(state="failed", urgent="print_failed", failed_at="t")
    after = value("printer", d)
    stale = ("stale", None)
    assert shown.urgent_event("printer", pvalue(), stale, d.data) is None
    assert shown.urgent_event("printer", None, after, d.data) is None


def test_a_failure_arriving_while_the_drawn_tile_is_stale_is_urgent_once_by_id():
    d = printer(state="failed", urgent="print_failed", failed_at="F2")
    after = value("printer", d)
    event = shown.urgent_event("printer", ("stale", None), after, d.data)
    assert event == "printer:F2"  # the caller's consumed list stops a refire


def test_a_failure_without_failed_at_falls_back_to_the_as_of_minute_when_fresh():
    d = printer(state="failed", urgent="print_failed", failed_at=None)
    d.data.pop("failed_at")
    after = value("printer", d)
    event = shown.urgent_event("printer", pvalue(), after, d.data, d.as_of)
    assert event is not None and event.startswith("printer:2026-")
    # A stale previous value with no failed_at cannot be keyed: no event.
    assert (
        shown.urgent_event("printer", ("stale", None), after, d.data, d.as_of) is None
    )


def test_two_real_failures_without_failed_at_get_different_ids():
    one = printer(state="failed", urgent="print_failed")
    two = BlockDoc(NOW + timedelta(minutes=9), 600, one.data)
    for d in (one, two):
        d.data.pop("failed_at", None)
    a = shown.urgent_event(
        "printer", pvalue(), value("printer", one), one.data, one.as_of
    )
    b = shown.urgent_event(
        "printer",
        pvalue(),
        value("printer", two, NOW + timedelta(minutes=9)),
        two.data,
        two.as_of,
    )
    assert a != b


def test_an_already_urgent_print_is_not_a_new_event():
    d = printer(state="failed", urgent="print_failed", failed_at="t")
    after = value("printer", d)
    assert shown.urgent_event("printer", after, after, d.data) is None


@pytest.mark.parametrize(
    "before, after, fires",
    [
        ("closed", "opening", True),
        ("closed", "open", True),
        ("closing", "opening", True),
        ("open", "closing", False),
        ("opening", "open", False),
        ("open", "open", False),
    ],
)
def test_garage_event_on_fresh_closed_or_closing_to_opening_or_open(
    before, after, fires
):
    new = doc({"state": after, "since": "S1"})
    event = shown.urgent_event(
        "garage", ("garage", before, False, False, True), value("garage", new), new.data
    )
    assert (event is not None) is fires


def test_garage_from_stale_is_not_an_event():
    new = doc({"state": "opening", "since": "S1"})
    assert (
        shown.urgent_event("garage", ("stale", "m"), value("garage", new), new.data)
        is None
    )


# --- the planner and the clock -----------------------------------------------------

T0 = datetime(2026, 11, 30, 9, 0, tzinfo=UTC)
KEY = ("board", "desk", ("window", "s1", "x"))


def vals(**over):
    base = {
        0: ("calendar", "a"),
        1: ("time", 9, 0),
        2: ("garage", "closed"),
        3: ("litter", "ready"),
        4: ("temp", 70),
        5: ("printer", "idle"),
        6: ("claude", "x"),
        -1: ("marker", False),
    }
    base.update({int(k[1:]): v for k, v in over.items()})
    return base


def drawn(**kw):
    fields = dict(key=KEY, layout="dense", values=vals(), last_push=T0, last_full=T0)
    fields.update(kw)
    return BoardDrawn(**fields)


def plan(now, new=None, prev="d", **kw):
    prev = drawn() if prev == "d" else prev
    return plan_board_redraw(
        key=KEY,
        layout="dense",
        values=new or vals(),
        drawn=prev,
        now=now,
        gap_minutes=5,
        last_push=kw.pop("last_push", prev.last_push if prev else None),
        **kw,
    )


def test_a_clock_step_back_does_not_freeze_the_board():
    later = T0 + timedelta(hours=2)
    d = drawn(last_push=later, last_full=later)
    # The wall clock is now T0 + 10 min, two hours behind the stamps.
    result = plan(
        T0 + timedelta(minutes=10), vals(v4=("temp", 71)), prev=d, last_push=later
    )
    assert result == ("full",)


def test_a_far_future_record_stamp_never_blocks_redraws(tmp_path):
    store = redraw.BoardDrawnStore(tmp_path / "d.json")
    store.save(
        drawn(
            last_push=datetime(2099, 1, 1, tzinfo=UTC),
            last_full=datetime(2099, 1, 1, tzinfo=UTC),
        )
    )
    loaded = store.load()
    assert plan(T0 + timedelta(minutes=1), prev=loaded, last_push=loaded.last_push) == (
        "full",
    )


def test_a_small_clock_skew_is_not_treated_as_a_step():
    d = drawn(last_push=T0 + timedelta(seconds=30))
    assert plan(
        T0 + timedelta(seconds=40), vals(v4=("temp", 71)), prev=d, last_push=d.last_push
    ) == ("none",)


def test_the_poller_treats_a_negative_elapsed_time_as_due():
    import httpx

    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(200, json={"blocks": {}})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        poller = boarddata.BoardDataPoller(client, "h")
        poller.poll(T0 + timedelta(hours=3), wanted=True)
        poller.poll(T0, wanted=True)  # the clock went back 3 hours
    assert len(calls) == 2


# --- the marker is a slot -----------------------------------------------------------


def test_a_marker_change_plans_a_region_over_the_corner():
    result = plan(T0 + timedelta(minutes=10), vals(**{"v-1": ("marker", True)}))
    assert result[0] == "region"
    left, top, right, bottom = result[1]
    assert left <= 778 and right >= 792 and top <= 8 and bottom >= 22


def test_consumed_events_survive_the_record(tmp_path):
    store = redraw.BoardDrawnStore(tmp_path / "d.json")
    store.save(drawn(consumed=("printer:t",)))
    assert store.load().consumed == ("printer:t",)


def test_after_push_remembers_fired_events_and_caps_them():
    rec = redraw.after_push(drawn(), KEY, "dense", vals(), T0, "region", fired=("a",))
    for index in range(20):
        rec = redraw.after_push(
            rec, KEY, "dense", vals(), T0, "region", fired=(f"e{index}",)
        )
    assert "e19" in rec.consumed and len(rec.consumed) <= 8


def test_after_push_survives_a_record_with_no_last_full():
    rec = drawn(last_full=None)
    out = redraw.after_push(rec, KEY, "dense", vals(), T0, "region")
    assert out.last_full == T0
