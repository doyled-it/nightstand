"""Review fixes for the block renderers: reducer and renderer in step."""

from __future__ import annotations

import time
from datetime import timedelta

import pytest
from PIL import Image, ImageDraw

from blocksamples import LA, NOW, SLOT_CASES, calendar_data, doc_for, iso, view
from nightstand.boards import shown
from nightstand.palette import PURE
from nightstand.screens.blocks import tints
from nightstand.screens.board import render_slot
from nightstand.sources.boarddata import BlockDoc


def tile(block, size, now=NOW, **kw) -> Image.Image:
    slot = SLOT_CASES[size]
    v = kw.pop("v", None) or view(block, slot, now=now, **kw)
    return render_slot(slot, block, {}, v, now, tz=LA).crop(slot.box)


def spy(monkeypatch) -> list[str]:
    drawn: list[str] = []
    original = ImageDraw.ImageDraw.text

    def record(self, xy, text, *args, **kwargs):
        drawn.append(text)
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", record)
    return drawn


def value(block, data, rect, now=NOW):
    doc = BlockDoc(now - timedelta(minutes=1), 600, data)
    return shown.shown_value(block, {}, doc, now, tz=LA, rect_size=rect)


# 1. all-day order -------------------------------------------------------------


@pytest.mark.parametrize("size", ["large-456", "wide"])
def test_swapping_two_all_day_events_changes_neither_value_nor_pixels(size):
    a = calendar_data()
    second = dict(a["events"][0], title="Recycling", calendar="cal-1")
    a["events"].insert(1, second)
    b = calendar_data()
    b["events"].insert(0, dict(second))
    slot = SLOT_CASES[size]
    va, vb = view("calendar", slot, data=a), view("calendar", slot, data=b)
    assert va.value == vb.value
    assert (
        tile("calendar", size, v=va).tobytes() == tile("calendar", size, v=vb).tobytes()
    )


# 2. printer name --------------------------------------------------------------


def test_a_rename_changes_the_large_value_and_pixels_but_not_a_small_value():
    big, small = SLOT_CASES["large-456"], SLOT_CASES["small-200x144"]
    one, two = doc_for("printer"), doc_for("printer", name="Cable clip")
    vo, vt = view("printer", big, data=one), view("printer", big, data=two)
    assert vo.value != vt.value
    assert (
        tile("printer", "large-456", v=vo).tobytes()
        != tile("printer", "large-456", v=vt).tobytes()
    )
    assert (
        view("printer", small, data=one).value == view("printer", small, data=two).value
    )


def test_the_name_is_hashed_in_the_value_never_stored():
    v = view("printer", SLOT_CASES["large-456"]).value
    assert "Phone stand v2" not in repr(v)
    name_hash = v[-2]
    assert isinstance(name_hash, str) and len(name_hash) == 8
    assert name_hash != "Phone stand v2"
    assert view("printer", SLOT_CASES["small-200x144"]).value[-2] is None


def test_urgent_stays_last_in_the_printer_value():
    d = doc_for("printer", state="failed", urgent="print_failed")
    assert view("printer", SLOT_CASES["large-456"], data=d).value[-1] is True
    assert view("printer", SLOT_CASES["small-200x144"], data=d).value[-1] is True


# 3. 12 hour times, tomorrow ---------------------------------------------------


def test_calendar_times_are_12_hour_with_am_pm(monkeypatch):
    drawn = spy(monkeypatch)
    tile("calendar", "large-456")
    assert "1:30" in drawn and "5:30" in drawn and "9:30" in drawn
    assert "PM" in drawn and "AM" in drawn
    assert "13:30" not in drawn and "09:30" not in drawn  # never 24 hour


def _tomorrow_data():
    data = calendar_data()
    tmrw = NOW + timedelta(days=1)
    data["events"].append(
        {
            "calendar": "cal-1",
            "start": iso(tmrw.replace(hour=8, minute=15, second=0, microsecond=0)),
            "end": iso(tmrw.replace(hour=9, minute=0, second=0, microsecond=0)),
            "title": "Early call",
            "all_day": False,
        }
    )
    data["events"] = [
        e for e in data["events"] if e["title"] in ("Standup", "Early call")
    ]
    return data


def test_an_event_on_a_later_local_day_says_tmrw(monkeypatch):
    drawn = spy(monkeypatch)
    tile("calendar", "large-456", data=_tomorrow_data())
    assert drawn.count("Tmrw") == 1 and "8:15" in drawn and "AM" in drawn


def test_the_day_flag_flips_once_at_local_midnight():
    data = _tomorrow_data()
    data["events"] = [e for e in data["events"] if e["title"] == "Early call"]
    size = (456, 456)
    before = value("calendar", data, size, NOW.replace(hour=23, minute=50))
    after = value(
        "calendar", data, size, (NOW + timedelta(days=1)).replace(hour=0, minute=5)
    )
    early = value("calendar", data, size, NOW)
    assert early == before  # the same local day: only the marker may differ
    assert before != after


def test_a_tomorrow_all_day_event_is_marked_in_the_strip(monkeypatch):
    data = calendar_data()
    day = (NOW + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    data["events"][0].update(start=iso(day), end=iso(day + timedelta(days=1)))
    drawn = spy(monkeypatch)
    tile("calendar", "large-456", data=data)
    assert any(t.startswith("Tmrw") and "Trash day" in t for t in drawn)


def test_the_stale_body_reads_12_hour(monkeypatch):
    now = NOW.replace(hour=20)
    slot = SLOT_CASES["small-200x144"]
    v = view("garage", slot, now=now, as_of=now - timedelta(hours=3))
    drawn = spy(monkeypatch)
    render_slot(slot, "garage", {}, v, now, tz=LA)
    # the longest label that fits a 200 px tile: "since" no longer fits with AM/PM
    assert "Garage: no data 5:43 PM" in drawn
    drawn.clear()
    early = view("garage", slot, now=NOW, as_of=NOW - timedelta(hours=3))
    render_slot(slot, "garage", {}, early, NOW, tz=LA)
    assert "Garage: no data 6:43 AM" in drawn


def test_large_tall_calendars_list_six_events():
    assert shown.calendar_event_count((456, 456)) == 6
    assert shown.calendar_event_count((352, 456)) == 6
    assert shown.calendar_event_count((776, 300)) == 6
    assert shown.calendar_event_count((776, 150)) == 3


def test_six_events_fit_the_tall_slots(monkeypatch):
    data = calendar_data()
    data["events"].append(
        dict(
            data["events"][1],
            title="Late chat",
            start=iso(NOW.replace(hour=20, minute=30)),
            end=iso(NOW.replace(hour=21)),
        )
    )
    drawn = spy(monkeypatch)
    img = tile("calendar", "large-352", data=data)
    assert "Dinner at home" in drawn  # the sixth timed event
    # nothing is drawn over the bottom outline
    bottom = img.crop((20, img.height - 8, img.width - 20, img.height - 5))
    assert {c for _, c in bottom.getcolors()} == {PURE["white"]}


# 4. run-time search -----------------------------------------------------------


def test_the_runtime_search_is_coarse_deterministic_and_bounded():
    assert tints.RUNTIME_STEP == 4
    assert tints._runtime_mix.cache_info().maxsize == 64
    a = tints.compute_mix("#7a3fbf", tints.RUNTIME_STEP)
    assert a == tints.compute_mix("#7a3fbf", tints.RUNTIME_STEP)
    assert all(count % tints.RUNTIME_STEP == 0 for _, count in a)
    assert sum(count for _, count in a) == 64


def test_the_runtime_search_is_structurally_cheap(monkeypatch):
    """Cost is bounded by candidates, not by wall time (CI runners vary).

    On the dev machine nine new colors take about 65 ms; the Pi estimate (15 to
    25 times slower at pure Python) is in the report. The exact search the fixed
    targets use evaluates about 40,000 candidates per color; step 4 about 3,100.
    """
    calls = 0
    real = tints._oklab

    def counted(rgb):
        nonlocal calls
        calls += 1
        return real(rgb)

    monkeypatch.setattr(tints, "_oklab", counted)
    tints._runtime_mix.cache_clear()
    assert tints.RUNTIME_STEP == 4
    t = tints.Tints()
    colors = [
        f"#{(i * 29) % 256:02x}{(i * 71 + 40) % 256:02x}{(i * 13 + 90) % 256:02x}"
        for i in range(9)
    ]
    start = time.perf_counter()
    for c in colors:
        t.color(c)
    elapsed = time.perf_counter() - start
    assert calls <= 9 * 3200, calls
    assert elapsed < 1.0, elapsed  # a loose guard against a runaway search


# 6. duplicate calendar ids ----------------------------------------------------


def test_a_duplicated_calendar_id_takes_the_first_in_sorted_order():
    base = calendar_data()
    a, b = dict(base), dict(base)
    a["calendars"] = base["calendars"] + [
        {"id": "cal-1", "color": "#112233", "stale": False}
    ]
    b["calendars"] = [{"id": "cal-1", "color": "#112233", "stale": False}] + base[
        "calendars"
    ]
    slot = SLOT_CASES["large-456"]
    va, vb = view("calendar", slot, data=a), view("calendar", slot, data=b)
    assert va.value == vb.value
    assert (
        tile("calendar", "large-456", v=va).tobytes()
        == tile("calendar", "large-456", v=vb).tobytes()
    )
    ids = [c[0] for c in va.value[3]]
    assert len(ids) == len(set(ids))


def test_tomorrow_golden(assert_golden):
    data = _tomorrow_data()
    data["events"].append(calendar_data()["events"][3])
    img = tile("calendar", "large-352", data=data)
    assert_golden(img, "block_calendar_tomorrow_large-352.png", 0.03)


def test_the_wide_slot_marks_a_tomorrow_event(monkeypatch):
    drawn = spy(monkeypatch)
    tile("calendar", "wide", data=_tomorrow_data())
    assert drawn.count("Tmrw") == 1 and "8:15" in drawn and "AM" in drawn


def test_the_wide_slot_marks_nothing_for_tonight(monkeypatch):
    drawn = spy(monkeypatch)
    tile("calendar", "wide")
    assert "Tmrw" not in drawn


def test_the_strip_and_band_read_the_day_flag_from_the_value(monkeypatch):
    data = calendar_data()
    day = (NOW + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    data["events"][0].update(start=iso(day), end=iso(day + timedelta(days=1)))
    for size, text in (("large-456", "Tmrw all day: Trash day"), ("wide", None)):
        slot = SLOT_CASES[size]
        v = view("calendar", slot, data=data)
        later = NOW + timedelta(days=1, hours=2)  # the render clock moved on
        drawn = spy(monkeypatch)
        render_slot(slot, "calendar", {}, v, later, tz=LA)
        monkeypatch.undo()
        want = text or "Tmrw all day: Trash day"
        assert any(t == want for t in drawn), (size, drawn[:6])


def test_the_day_flag_follows_the_frame_zone_not_utc():
    data = _tomorrow_data()
    data["events"] = [e for e in data["events"] if e["title"] == "Early call"]
    # 16:00 PST is 00:00 UTC: the value must not move across it.
    a = value("calendar", data, (456, 456), NOW.replace(hour=15, minute=59))
    b = value("calendar", data, (456, 456), NOW.replace(hour=16, minute=1))
    assert a == b


def test_tomorrow_wide_golden(assert_golden):
    data = _tomorrow_data()
    data["events"].append(calendar_data()["events"][3])
    img = tile("calendar", "wide", data=data)
    assert_golden(img, "block_calendar_tomorrow_wide.png", 0.03)
