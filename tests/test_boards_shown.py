"""Shown-value reducers: change only when the change matters."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from blocksamples import doc_for
from blocksamples import forecast as make_forecast
from nightstand.boards import shown
from nightstand.sources.boarddata import BlockDoc
from nightstand.sources.weather import Forecast

LA = ZoneInfo("America/Los_Angeles")
NOW = datetime(2026, 11, 30, 9, 40, tzinfo=LA)


def doc(data, age_s=30, stale_after_s=600, as_of="auto"):
    stamp = NOW - timedelta(seconds=age_s) if as_of == "auto" else as_of
    return BlockDoc(as_of=stamp, stale_after_s=stale_after_s, data=data)


def value(block, d, now=NOW, options=None, rect=None, forecast=None, weather_at=None):
    return shown.shown_value(
        block,
        options or {},
        d,
        now,
        tz=LA,
        rect_size=rect or (200, 144),
        forecast=forecast,
        forecast_at=weather_at,
    )


# --- time ---------------------------------------------------------------------


def test_time_floors_to_fifteen_minutes():
    a = value("time", None, NOW.replace(minute=40))
    assert a == value("time", None, NOW.replace(minute=44, second=59))
    assert a != value("time", None, NOW.replace(minute=45))
    assert shown.display_minute(NOW.replace(minute=44)) == (9, 30)


def test_time_uses_the_local_zone():
    utc = NOW.astimezone(UTC)
    assert value("time", None, utc) == value("time", None, NOW)


# --- calendar -----------------------------------------------------------------


def ev(start_h, start_m, title, cal="cal-1", mins=45, all_day=False):
    start = NOW.replace(hour=start_h, minute=start_m, second=0)
    return {
        "calendar": cal,
        "start": start.isoformat(),
        "end": (start + timedelta(minutes=mins)).isoformat(),
        "title": title,
        "all_day": all_day,
    }


def cal(events, **kw):
    return doc(
        {
            "calendars": [
                {"id": "cal-1", "kind": "google", "color": None, "stale": False}
            ],
            "events": events,
        },
        **kw,
    )


def cal_value(events, now=NOW, options=None, rect=(776, 150)):
    return value("calendar", cal(events, as_of=now), now, options, rect)


BASE = [
    ev(11, 0, "Planning sync"),
    ev(13, 30, "Design review"),
    ev(15, 0, "Parcel pickup"),
    ev(17, 30, "Dinner"),
]


def test_calendar_changes_when_a_visible_event_appears_or_changes():
    base = cal_value(BASE[:3])
    assert cal_value(BASE[:3]) == base
    assert cal_value([ev(11, 0, "Planning sync 2")] + BASE[1:3]) != base
    assert cal_value([ev(11, 5, "Planning sync")] + BASE[1:3]) != base
    assert cal_value([ev(9, 50, "New")] + BASE[:2]) != base


def test_calendar_ignores_events_beyond_the_slots_count():
    # A wide slot shows 3 events; a fourth appearing is not a change.
    assert cal_value(BASE) == cal_value(BASE[:3] + [ev(19, 0, "Late")])


def test_calendar_a_large_slot_shows_more():
    big = [ev(10 + i, 0, f"E{i}") for i in range(1, 8)]
    wide = cal_value(big, rect=(776, 150))
    large = cal_value(big, rect=(352, 456))
    assert wide != large
    assert cal_value(big[:6] + [ev(23, 0, "x")], rect=(352, 456)) == cal_value(
        big[:6], rect=(352, 456)
    )


def test_calendar_title_is_hashed_never_stored():
    v = cal_value(BASE[:3])
    assert "Planning sync" not in repr(v)
    assert "Design review" not in repr(v)


def test_calendar_marker_flips_within_ten_minutes_of_a_start():
    far = cal_value(BASE[:3], NOW.replace(hour=10, minute=40))
    near = cal_value(BASE[:3], NOW.replace(hour=10, minute=50))
    just_after = cal_value(BASE[:3], NOW.replace(hour=10, minute=49))
    assert far == just_after  # 11 minutes out is not "soon"
    assert far != near  # 10 minutes out is


def test_calendar_marker_and_drop_off_at_start_and_end():
    soon = cal_value(BASE[:3], NOW.replace(hour=10, minute=55))
    started = cal_value(BASE[:3], NOW.replace(hour=11, minute=0))
    over = cal_value(BASE[:3], NOW.replace(hour=11, minute=45))
    assert len({soon, started, over}) == 3


def test_calendar_filters_by_the_slots_calendars():
    events = [
        ev(11, 0, "Work thing", cal="cal-1"),
        ev(12, 0, "Home thing", cal="cal-2"),
    ]
    only_two = cal_value(events, options={"calendars": ["cal-2"]})
    only_one = cal_value(events, options={"calendars": ["cal-1"]})
    everything = cal_value(events, options={"calendars": None})
    assert len({only_two, only_one, everything}) == 3


def test_calendar_all_day_events_are_part_of_the_value():
    plain = cal_value(BASE[:3])
    all_day = cal_value(BASE[:3] + [ev(0, 0, "Trash day", all_day=True, mins=1440)])
    assert plain != all_day


def test_calendar_survives_junk_events():
    junk = [{"start": "x"}, 5, {"calendar": "cal-1", "start": NOW.isoformat()}, None]
    cal_value(junk + BASE[:1])  # must not raise


# --- garage -------------------------------------------------------------------


@pytest.mark.parametrize("state", ["open", "closed", "opening", "closing"])
def test_garage_value_is_its_state(state):
    assert value("garage", doc({"state": state, "position": 40}))[1] == state


def test_garage_ignores_position_and_since():
    a = value("garage", doc({"state": "open", "position": 100, "since": "a"}))
    b = value("garage", doc({"state": "open", "position": 99, "since": "b"}))
    assert a == b


def test_garage_unknown_state_is_unknown():
    assert value("garage", doc({"state": "ajar"}))[1] == "unknown"


# --- litter -------------------------------------------------------------------


def litter(**over):
    base = {
        "state": "ready",
        "state_text": "Ready",
        "drawer_percent": 42,
        "online": True,
    }
    base.update(over)
    return doc(base)


def test_litter_drawer_steps_by_ten_percent():
    assert value("litter", litter(drawer_percent=41)) == value(
        "litter", litter(drawer_percent=49)
    )
    assert value("litter", litter(drawer_percent=49)) != value(
        "litter", litter(drawer_percent=50)
    )


def test_litter_state_word_and_online_count():
    base = value("litter", litter())
    assert value("litter", litter(state_text="Cleaning")) != base
    assert value("litter", litter(online=False)) != base


# --- printer ------------------------------------------------------------------


def printer(**over):
    base = {"state": "printing", "percent": 30, "minutes_left": 165}
    base.update(over)
    return doc(base)


def test_printer_steps():
    base = value("printer", printer())
    assert value("printer", printer(percent=39)) == base
    assert value("printer", printer(percent=40)) != base
    assert value("printer", printer(minutes_left=179)) == base
    assert value("printer", printer(minutes_left=180)) != base
    assert value("printer", printer(state="paused")) != base


# --- claude -------------------------------------------------------------------


def claude(five=62, week=35, reset="2026-11-30T12:10:00-08:00"):
    return doc(
        {
            "limits": [
                {"label": "5 hours", "percent": five, "resets_at": reset},
                {
                    "label": "Week",
                    "percent": week,
                    "resets_at": "2026-12-04T08:00:00-08:00",
                },
            ]
        }
    )


# --- indoor temperature -------------------------------------------------------


def test_temp_is_whole_degrees():
    a = value("temp", doc({"temp_f": 73.6}))
    assert a == value("temp", doc({"temp_f": 74.4}))
    assert a != value("temp", doc({"temp_f": 74.5}))


# --- weather ------------------------------------------------------------------


def a_forecast(now_temp=60):
    return Forecast(
        now_temp=now_temp,
        description="Clear",
        high=70,
        low=50,
        hours=(),
        sunrise=None,
        sunset=None,
        uv_peak=3,
        uv_peak_time=None,
    )


def test_weather_without_a_forecast_is_stale():
    assert value("weather", None, forecast=None)[0] == "stale"


def test_weather_goes_stale_two_hours_after_the_last_good_fetch():
    f = a_forecast()
    fresh = value("weather", None, NOW, forecast=f, weather_at=NOW - timedelta(hours=1))
    old = value("weather", None, NOW, forecast=f, weather_at=NOW - timedelta(hours=3))
    assert fresh[0] == "weather" and old[0] == "stale"


# --- staleness ----------------------------------------------------------------


def test_a_stale_block_is_stale_with_its_as_of_minute():
    d = doc({"state": "closed"}, age_s=1000, stale_after_s=300)
    v = value("garage", d)
    assert v[0] == "stale" and v[1] == (NOW - timedelta(seconds=1000)).astimezone(
        UTC
    ).strftime("%Y-%m-%dT%H:%MZ")


# A stale block keeps its last value: ("stale", as_of minute, the live value).
KEPT = [
    (b, doc_for(b, NOW), rect)
    for b, rect in (
        ("calendar", (456, 456)),
        ("garage", (200, 144)),
        ("litter", (200, 144)),
        ("printer", (200, 144)),
        ("printer", (456, 456)),
        ("claude", (200, 144)),
        ("temp", (200, 144)),
    )
]


@pytest.mark.parametrize(("block", "data", "rect"), KEPT)
def test_stale_with_data_wraps_the_live_value(block, data, rect):
    old = doc(data, age_s=3 * 3600)
    # the live value of the last data, at the time of that data
    live = value(block, doc(data, as_of=old.as_of), old.as_of, rect=rect)
    stale = value(block, old, rect=rect)
    assert live[0] == block
    assert stale == ("stale", shown._minute(old.as_of), live)
    # null data: nothing to keep
    nothing = BlockDoc(as_of=old.as_of, stale_after_s=600, data=None)
    assert value(block, nothing, rect=rect) == ("stale", None)
    # and back to live is a change
    assert value(block, doc(data, age_s=0), rect=rect) != stale
    assert hash(stale) is not None


@pytest.mark.parametrize(("block", "data", "rect"), KEPT)
def test_stale_value_changes_only_with_the_wrapped_value_or_the_minute(
    block, data, rect
):
    old = doc(data, age_s=3 * 3600)
    base = value(block, old, rect=rect)
    # the kept value is a frozen snapshot: the clock never moves it
    for later in (7, 120, 3000):
        assert value(block, old, NOW + timedelta(minutes=later), rect=rect) == base
    # a new last-good minute changes it
    older = doc(data, age_s=4 * 3600)
    assert value(block, older, rect=rect) != base


def test_a_stale_garage_value_change_is_a_change():
    a = value("garage", doc({"state": "closed"}, age_s=3 * 3600))
    b = value("garage", doc({"state": "open"}, age_s=3 * 3600))
    assert a != b and a[0] == b[0] == "stale"


def test_the_printer_offline_with_data_keeps_its_last_state():
    data = {"state": "printing", "percent": 34, "online": False}
    live = value("printer", doc(data, age_s=30))
    assert live[0] == "printer" and live[5] is False
    stale = value("printer", doc(data, age_s=3 * 3600))
    assert stale[0] == "stale" and stale[2][:3] == ("printer", "printing", 30)
    # the kept value reads online so the tile shows the last state under the strip
    assert stale[2][5] is True


def test_a_stale_offline_and_online_printer_with_the_same_data_are_equal():
    on = {"state": "printing", "percent": 34, "online": True}
    off = {"state": "printing", "percent": 34, "online": False}
    assert value("printer", doc(on, age_s=3 * 3600)) == value(
        "printer", doc(off, age_s=3 * 3600)
    )


def test_a_stale_printer_age_is_frozen_at_the_last_good_time():
    ended = (NOW - timedelta(hours=3, minutes=20)).isoformat()
    data = {"state": "finished", "finished_at": ended, "online": True}
    old = doc(data, age_s=3 * 3600)
    first = value("printer", old)
    assert first[2][4] == "m15"  # twenty minutes before the last good data
    assert value("printer", old, NOW + timedelta(hours=2)) == first
    assert value("printer", old, NOW + timedelta(hours=60)) == first


def test_a_stale_calendar_is_computed_at_the_last_good_time():
    data = doc_for("calendar", NOW)
    old = doc(data, age_s=3 * 3600)  # last good at 06:43; events at 09:30 and later
    first = value("calendar", old, rect=(456, 456))
    # nothing had started at 06:43, so no event is marked now or soon
    assert all(row[-1] is None for row in first[2][1])
    assert value("calendar", old, NOW + timedelta(hours=2), rect=(456, 456)) == first


def test_a_stale_calendar_keeps_a_running_event_marked_now():
    start = NOW - timedelta(hours=3)
    data = {
        "calendars": [
            {"id": "cal-1", "kind": "google", "color": "#336699", "stale": False}
        ],
        "events": [
            {
                "calendar": "cal-1",
                "start": (start - timedelta(minutes=5)).isoformat(),
                "end": (start + timedelta(hours=5)).isoformat(),
                "title": "Long meeting",
                "all_day": False,
            }
        ],
    }
    old = doc(data, age_s=3 * 3600)
    first = value("calendar", old, rect=(456, 456))
    assert first[2][1][0][-1] == "now"
    assert value("calendar", old, NOW + timedelta(hours=8), rect=(456, 456)) == first


def test_no_urgent_event_for_a_failure_already_drawn_under_a_stale_tile():
    data = {
        "state": "failed",
        "urgent": "print_failed",
        "failed_at": "x",
        "online": True,
    }
    kept = value("printer", doc(data, age_s=3 * 3600))
    fresh = value("printer", doc(data, age_s=10))
    assert shown.urgent_event("printer", kept, fresh, data) is None
    # a failure that was not urgent before still fires
    calm = value("printer", doc({"state": "printing", "online": True}, age_s=3 * 3600))
    assert shown.urgent_event("printer", calm, fresh, data) == "printer:x"


def test_the_claude_last_limits_are_kept():
    data = doc_for("claude", NOW)
    stale = value("claude", doc(data, age_s=3 * 3600))
    assert stale[2][0] == "claude" and stale[2][1] is not None


def test_stale_weather_keeps_the_last_forecast():
    fc = make_forecast()
    live = value("weather", None, forecast=fc, weather_at=NOW - timedelta(minutes=5))
    old = NOW - timedelta(hours=3)
    stale = value("weather", None, forecast=fc, weather_at=old)
    assert stale == ("stale", shown._minute(old), live)
    assert value("weather", None, forecast=None) == ("stale", None)


def test_a_reducer_that_raises_keeps_no_value(monkeypatch):
    def boom(*args):
        raise ValueError("odd data")

    monkeypatch.setitem(shown._REDUCERS, "garage", boom)
    stale = doc({"state": "closed"}, age_s=3 * 3600)
    assert value("garage", stale) == ("stale", None)
    assert value("garage", doc({"state": "closed"})) == ("stale", None)


def test_a_value_going_stale_or_returning_is_a_change():
    fresh = value("garage", doc({"state": "closed"}, age_s=100))
    stale = value(
        "garage", doc({"state": "closed"}, age_s=100), NOW + timedelta(minutes=10)
    )
    back = value(
        "garage", doc({"state": "closed"}, age_s=0), NOW + timedelta(minutes=10)
    )
    assert stale != fresh
    assert back != stale


def test_a_stale_value_is_steady_while_it_stays_stale():
    d = doc({"state": "closed"}, age_s=1000, stale_after_s=300)
    assert value("garage", d) == value("garage", d, NOW + timedelta(minutes=5))


def test_null_data_is_stale_with_no_as_of():
    d = BlockDoc(as_of=None, stale_after_s=300, data=None)
    assert value("garage", d) == ("stale", None)


def test_missing_envelope_is_stale():
    assert value("garage", None) == ("stale", None)


# --- urgent -------------------------------------------------------------------


# --- titles never reach a log -------------------------------------------------


def test_reducing_logs_nothing(caplog):
    caplog.set_level(logging.DEBUG)
    cal_value(BASE)
    assert "Planning" not in caplog.text


def test_weather_follows_the_forecast_content_not_the_clock():
    f = a_forecast()
    at = NOW - timedelta(minutes=5)
    a = value("weather", None, NOW.replace(minute=40), forecast=f, weather_at=at)
    assert a == value(
        "weather", None, NOW.replace(hour=10, minute=0), forecast=f, weather_at=at
    )
    assert a != value(
        "weather", None, NOW, forecast=a_forecast(now_temp=61), weather_at=at
    )


def test_garage_obstruction_lockout_and_link_are_part_of_the_value():
    base = value("garage", doc({"state": "closed"}))
    for field in ("obstruction", "lockout"):
        assert value("garage", doc({"state": "closed", field: True})) != base
    assert value("garage", doc({"state": "closed", "link_up": False})) != base


def test_litter_level_and_full_drawer_are_part_of_the_value():
    base = value("litter", litter())
    assert value("litter", litter(litter_percent=15)) != base
    assert value("litter", litter(drawer_full=True)) != base


def test_temp_target_and_mode_are_part_of_the_value():
    base = value("temp", doc({"temp_f": 70, "target_f": 72, "mode": "heat"}))
    assert value("temp", doc({"temp_f": 70, "target_f": 73, "mode": "heat"})) != base
    assert value("temp", doc({"temp_f": 70, "target_f": 72, "mode": "cool"})) != base


def test_printer_online_and_urgent_are_part_of_the_value():
    base = value("printer", printer())
    assert value("printer", printer(online=False)) != base
    assert value("printer", printer(state="failed", urgent="print_failed")) != value(
        "printer", printer(state="failed")
    )
