"""The weather tile draws a moon between sunset and sunrise."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from PIL import ImageChops

import nightstand.screens.blocks.kit as kit
from blocksamples import LA, SLOT_CASES, forecast, view
from nightstand.screens.board import render_slot

DAY = datetime(2026, 11, 30, 12, 0, tzinfo=LA)
RISE = datetime(2026, 11, 30, 7, 0, tzinfo=LA)
SET = datetime(2026, 11, 30, 16, 48, tzinfo=LA)


def fc(description="Clear sky", rise=RISE, sunset=SET):
    return replace(forecast(description), sunrise=rise, sunset=sunset)


def shown_at(when, **kw):
    v = view("weather", SLOT_CASES["large-456"], now=when, fc=fc(**kw), as_of=when)
    return v.value


def night_flag(when, **kw):
    value = shown_at(when, **kw)
    assert value[0] == "weather"
    return value[5]


def test_noon_is_day_and_midnight_is_night():
    assert night_flag(DAY) is False
    assert night_flag(datetime(2026, 11, 30, 23, 0, tzinfo=LA)) is True
    assert night_flag(datetime(2026, 11, 30, 3, 0, tzinfo=LA)) is True


def test_the_boundaries_sunrise_is_day_and_sunset_is_night():
    assert night_flag(RISE - timedelta(minutes=1)) is True
    assert night_flag(RISE) is False
    assert night_flag(SET - timedelta(minutes=1)) is False
    assert night_flag(SET) is True


def test_no_sun_times_reads_as_day():
    assert (
        night_flag(datetime(2026, 11, 30, 23, 0, tzinfo=LA), rise=None, sunset=None)
        is False
    )
    assert night_flag(datetime(2026, 11, 30, 23, 0, tzinfo=LA), rise=None) is False


def test_the_value_flips_at_dusk_so_the_planner_redraws():
    assert shown_at(SET - timedelta(minutes=1)) != shown_at(SET)


def test_a_stale_value_keeps_the_day_or_night_it_had():
    last_good = SET - timedelta(minutes=30)
    late = last_good + timedelta(hours=3)  # past sunset now, stale
    v = view("weather", SLOT_CASES["large-456"], now=late, fc=fc(), as_of=last_good)
    assert v.value[0] == "stale"
    assert v.value[2][5] is False


def _icons(monkeypatch):
    calls = []
    for name in ("sun", "moon"):
        original = getattr(kit, name)

        def spy(*a, _n=name, _o=original, **k):
            calls.append(_n)
            return _o(*a, **k)

        monkeypatch.setattr(kit, name, spy)
    return calls


def draw(when, description):
    slot = SLOT_CASES["large-456"]
    v = view("weather", slot, now=when, fc=fc(description), as_of=when)
    return render_slot(slot, "weather", {}, v, when, tz=LA).crop(slot.box)


@pytest.mark.parametrize("description", ["Clear sky", "Mainly clear", "Partly cloudy"])
def test_night_clear_and_partly_draw_a_moon_not_a_sun(monkeypatch, description):
    calls = _icons(monkeypatch)
    draw(datetime(2026, 11, 30, 22, 0, tzinfo=LA), description)
    assert "moon" in calls and "sun" not in calls


@pytest.mark.parametrize("description", ["Clear sky", "Partly cloudy"])
def test_day_draws_a_sun_not_a_moon(monkeypatch, description):
    calls = _icons(monkeypatch)
    draw(DAY, description)
    assert "sun" in calls and "moon" not in calls


@pytest.mark.parametrize("description", ["Light rain", "Snow", "Fog", "Overcast"])
def test_other_conditions_keep_their_icon_at_night(description):
    night = draw(datetime(2026, 11, 30, 22, 0, tzinfo=LA), description)
    day = draw(DAY, description)
    # the 12 hour clock is not drawn in the tile, so the pixels are equal
    assert (
        ImageChops.difference(night.convert("RGB"), day.convert("RGB")).getbbox()
        is None
    )
