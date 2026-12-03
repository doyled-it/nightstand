"""12 hour clock with AM or PM on every board: widths, bounds and shown values."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

import pytest
from PIL import Image, ImageChops, ImageDraw

from blocksamples import (
    LA,
    NOW,
    SLOT_CASES,
    calendar_data,
    doc_for,
    full_board,
    iso,
    sizes_for,
    view,
)
from nightstand.boards.layouts import SLOTS
from nightstand.boards.shown import floor_time
from nightstand.boards.spec import block_fits
from nightstand.screens.board import render_board, render_slot

LATE = datetime(2026, 11, 30, 23, 55, tzinfo=LA)  # events soon and tomorrow
NOON = datetime(2026, 11, 30, 12, 30, tzinfo=LA)
LAYOUTS = ["dense", "six", "two-wide-four", "focus", "one-big-four"]
KINDS = ["calendar", "weather", "temp", "garage", "litter", "printer", "claude"]
LONG = "Quarterly planning and budget review with everyone"


def worst_calendar(now: datetime) -> dict:
    """Longest times (12:30 PM, 10:30 PM, 12:30 AM tomorrow), soon and Tmrw chips."""
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)

    def ev(start, title, cal="cal-1"):
        return {
            "calendar": cal,
            "start": iso(start),
            "end": iso(start + timedelta(minutes=45)),
            "title": title,
            "all_day": False,
        }

    return {
        "calendars": calendar_data(now)["calendars"],
        "events": [
            {
                "calendar": "cal-2",
                "start": iso(day),
                "end": iso(day + timedelta(days=1)),
                "title": "Trash day and recycling pickup",
                "all_day": True,
            },
            ev(now + timedelta(minutes=3), LONG),
            ev(day + timedelta(days=1, minutes=30), LONG, "cal-2"),
            ev(day + timedelta(days=1, hours=12, minutes=30), LONG, "cal-3"),
            ev(day + timedelta(days=1, hours=22, minutes=30), LONG, "cal-4"),
            ev(day + timedelta(days=1, hours=10, minutes=30), LONG),
            ev(day + timedelta(days=1, hours=11, minutes=30), LONG),
        ],
    }


def worst_view(block, slot, now):
    if block == "calendar":
        return view(block, slot, now=now, data=worst_calendar(now))
    if block == "claude":
        data = doc_for("claude", now)
        for limit in data["limits"]:
            limit["resets_at"] = iso(now.replace(hour=12, minute=30))
        return view(block, slot, now=now, data=data)
    return view(block, slot, now=now)


TIME = re.compile(r"\d{1,2}:\d\d|^(AM|PM)$|since|no data|stale|resets|Tmrw")


def drawn_text(monkeypatch):
    """Every time-bearing text drawn as ``(text, left, right)`` in image pixels."""
    seen: list[tuple[str, float, float]] = []
    original = ImageDraw.ImageDraw.text

    def record(self, xy, text, *args, **kwargs):
        font = kwargs.get("font")
        anchor = kwargs.get("anchor") or "la"
        if font is not None and isinstance(text, str) and TIME.search(text):
            width = self.textlength(text, font=font)
            x = xy[0]
            left = {"l": x, "m": x - width / 2, "r": x - width}[anchor[0]]
            seen.append((text, left, left + width))
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", record)
    return seen


@pytest.mark.parametrize("block", [*KINDS, "time"])
@pytest.mark.parametrize("now", [LATE, NOON, NOW])
def test_every_time_stays_inside_the_tile_at_every_slot_width(block, now, monkeypatch):
    for size, slot in SLOT_CASES.items():
        if not block_fits(block, slot.size):
            continue
        seen = drawn_text(monkeypatch)
        v = worst_view(block, slot, now)
        render_slot(slot, block, {}, v, now, tz=LA)
        for text, left, right in seen:
            assert left >= slot.x + 6, (block, size, text, left)
            assert right <= slot.x + slot.w - 12, (block, size, text, right)
        monkeypatch.undo()


@pytest.mark.parametrize("block", [*KINDS])
def test_the_stale_text_fits_the_tile_with_the_longest_time(block, monkeypatch):
    since = NOON.replace(hour=12, minute=30)  # "12:30 PM" is the widest
    for size in sizes_for(block):
        slot = SLOT_CASES[size]
        seen = drawn_text(monkeypatch)
        stale_view = view(block, slot, now=NOON, as_of=since)
        render_slot(slot, block, {}, stale_view, NOON + timedelta(hours=3), tz=LA)
        for text, _, right in seen:
            assert right <= slot.x + slot.w - 12, (block, size, text)
        monkeypatch.undo()


@pytest.mark.parametrize("block", KINDS)
def test_the_no_data_body_fits_the_tile_with_the_longest_time(block, monkeypatch):
    from nightstand.screens.board import BlockView

    for size in sizes_for(block):
        slot = SLOT_CASES[size]
        for stamp in ("2026-11-30T20:30Z", "2026-12-01T08:30Z"):  # 12:30 PM, 12:30 AM
            v = BlockView(block, {}, None, ("stale", stamp), True)
            seen = drawn_text(monkeypatch)
            render_slot(slot, block, {}, v, NOON, tz=LA)
            assert any("since" in t for t, _, _ in seen), (block, size)
            for text, left, right in seen:
                assert left >= slot.x + 6 and right <= slot.x + slot.w - 12, (
                    block,
                    size,
                    text,
                )
            monkeypatch.undo()


@pytest.mark.parametrize("layout", LAYOUTS)
@pytest.mark.parametrize("stale", [False, True])
def test_a_board_draws_nothing_outside_its_tiles_with_the_longest_times(
    layout, stale
):
    blocks: list[str] = []
    for slot in SLOTS[layout]:
        blocks.append(
            next(
                b
                for b in ["time", *KINDS]
                if block_fits(b, slot.size) and b not in blocks
            )
        )
    now = LATE
    board, _ = full_board(layout, blocks, now=now)
    views = []
    for b, s in zip(blocks, SLOTS[layout], strict=True):
        if stale:
            old = now - timedelta(hours=11, minutes=25)
            views.append(view(b, s, now=now, as_of=old))
        else:
            views.append(worst_view(b, s, now))
    image = render_board(board, layout, views, now, tz=LA).convert("RGB")
    inside = Image.new("L", image.size, 0)
    for s in SLOTS[layout]:
        inside.paste(255, s.box)
    white = Image.new("RGB", image.size, (255, 255, 255))
    outside = Image.composite(white, image, inside)
    assert ImageChops.difference(outside, white).getbbox() is None


def test_the_time_blocks_shown_value_still_steps_on_the_quarter_hour():
    slot = SLOT_CASES["large-776"]
    base = NOW.replace(hour=18, minute=45, second=0)
    same = [
        view("time", slot, now=base + timedelta(minutes=m)).value for m in (0, 7, 14)
    ]
    assert len(set(same)) == 1
    assert view("time", slot, now=base + timedelta(minutes=15)).value != same[0]
    assert floor_time(base + timedelta(minutes=14), LA).minute == 45


def test_equal_time_values_draw_equal_pixels():
    slot = SLOT_CASES["large-776"]
    base = NOW.replace(hour=18, minute=45, second=0)
    a = render_slot(slot, "time", {}, view("time", slot, now=base), base, tz=LA)
    later = base + timedelta(minutes=14, seconds=50)
    b = render_slot(slot, "time", {}, view("time", slot, now=later), later, tz=LA)
    assert ImageChops.difference(a.convert("RGB"), b.convert("RGB")).getbbox() is None


def test_the_time_block_reads_pm_in_the_evening(monkeypatch):
    slot = SLOT_CASES["large-776"]
    now = NOW.replace(hour=18, minute=45)
    seen = drawn_text(monkeypatch)
    render_slot(slot, "time", {}, view("time", slot, now=now), now, tz=LA)
    texts = [t for t, _, _ in seen]
    assert "6:45" in texts and "PM" in texts and "18:45" not in texts
