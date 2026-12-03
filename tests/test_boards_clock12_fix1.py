"""Fix round 1 for the 12 hour clock: overlaps, weekday, board coverage, zones."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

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
from nightstand.boards.spec import block_fits
from nightstand.screens.blocks.kit import Pen, cap
from nightstand.screens.board import BlockView, render_board, render_slot
from nightstand.text import font as bundled_font
from test_boards_clock12 import KINDS, LATE, LAYOUTS, worst_view

DOT_GAP = 4  # the clock's right edge to the dot's left edge, at least


class Seen:
    """Texts (with boxes) and ellipses drawn by one render."""

    def __init__(self, monkeypatch):
        self.texts: list[dict] = []
        self.dots: list[tuple[float, float, float, float]] = []
        text = ImageDraw.ImageDraw.text
        ellipse = ImageDraw.ImageDraw.ellipse
        me = self

        def rec_text(self, xy, s, *args, **kw):
            font, anchor = kw.get("font"), kw.get("anchor") or "la"
            if font is not None and isinstance(s, str):
                w = self.textlength(s, font=font)
                left = {"l": xy[0], "m": xy[0] - w / 2, "r": xy[0] - w}[anchor[0]]
                base = xy[1] if anchor[1] == "s" else xy[1] + cap(font.size)
                me.texts.append(
                    {
                        "text": s,
                        "left": left,
                        "right": left + w,
                        "top": base - cap(font.size),
                        "bottom": base,
                        "size": font.size,
                    }
                )
            return text(self, xy, s, *args, **kw)

        def rec_ellipse(self, box, *args, **kw):
            me.dots.append(tuple(box))
            return ellipse(self, box, *args, **kw)

        monkeypatch.setattr(ImageDraw.ImageDraw, "text", rec_text)
        monkeypatch.setattr(ImageDraw.ImageDraw, "ellipse", rec_ellipse)

    def find(self, pattern):
        return [t for t in self.texts if re.fullmatch(pattern, t["text"])]


def clear(a, b, gap) -> bool:
    """Whether two boxes are at least ``gap`` apart on x or on y."""
    return (
        a["right"] + gap <= b["left"]
        or b["right"] + gap <= a["left"]
        or a["bottom"] + gap <= b["top"]
        or b["bottom"] + gap <= a["top"]
    )


def at(day: datetime, hour, minute=0, days=0) -> datetime:
    return day.replace(hour=hour, minute=minute, second=0, microsecond=0) + timedelta(
        days=days
    )


def event(start, title, cal="cal-1"):
    return {
        "calendar": cal,
        "start": iso(start),
        "end": iso(start + timedelta(minutes=40)),
        "title": title,
        "all_day": False,
    }


def midnight_data(now):
    data = calendar_data(now)
    data["events"] = [
        event(at(now, 0, 3, days=1), "Midnight call"),
        event(at(now, 10, 44, days=1), "Late sync", "cal-2"),
    ]
    return data


def test_the_wide_band_stacks_tmrw_when_a_chip_would_cover_it(monkeypatch):
    slot = SLOT_CASES["wide"]
    seen = Seen(monkeypatch)
    v = view("calendar", slot, now=LATE, data=midnight_data(LATE))
    render_slot(slot, "calendar", {}, v, LATE, tz=LA)
    tmrw = seen.find("Tmrw")[0]
    chip = seen.find("Soon")[0]
    chip = {**chip, "left": chip["left"] - 9, "right": chip["right"] + 9}
    digits = seen.find(r"12:03")[0]
    suffix = seen.find("AM")[0]
    assert clear(tmrw, chip, 4), (tmrw, chip)
    assert clear(tmrw, digits, 2) and clear(tmrw, suffix, 2)
    assert tmrw["bottom"] <= digits["top"] - 2  # stacked above the time
    dot = seen.dots[0]
    assert tmrw["right"] <= dot[0] or tmrw["bottom"] <= dot[1] or tmrw["top"] >= dot[3]


def test_tmrw_stays_inline_in_the_wide_band_without_a_chip(monkeypatch):
    slot = SLOT_CASES["wide"]
    seen = Seen(monkeypatch)
    data = calendar_data(NOW)
    data["events"] = [event(at(NOW, 8, 15, days=1), "Early call")]
    render_slot(slot, "calendar", {}, view("calendar", slot, data=data), NOW, tz=LA)
    tmrw, digits = seen.find("Tmrw")[0], seen.find(r"8:15")[0]
    mid = lambda t: (t["top"] + t["bottom"]) / 2  # noqa: E731
    assert abs(mid(tmrw) - mid(digits)) < 4


@pytest.mark.parametrize("size", ["large-352", "large-456", "large-776", "wide"])
def test_the_dot_clears_the_widest_clock(size, monkeypatch):
    slot = SLOT_CASES[size]
    data = calendar_data(NOW)
    data["events"] = [
        event(at(NOW, 10, 44, days=0), "Widest", "cal-1"),
        event(at(NOW, 11, 44), "Next widest", "cal-2"),
        event(at(NOW, 12, 44), "Noon ish", "cal-3"),
    ]
    seen = Seen(monkeypatch)
    render_slot(slot, "calendar", {}, view("calendar", slot, data=data), NOW, tz=LA)
    suffixes = seen.find(r"AM|PM")
    assert suffixes and seen.dots
    for dot in seen.dots:
        cy = (dot[1] + dot[3]) / 2
        row = min(
            (s for s in suffixes if s["left"] < dot[0]),
            key=lambda s: abs((s["top"] + s["bottom"]) / 2 - cy),
        )
        assert dot[0] - row["right"] >= DOT_GAP, (size, row["text"], dot)


def test_weekly_reset_keeps_its_weekday_and_a_readable_size_at_large_352(monkeypatch):
    slot = SLOT_CASES["large-352"]
    for minute in (0, 30):
        data = doc_for("claude", NOW)
        data["limits"][1]["resets_at"] = iso(at(NOW, 8, minute, days=3))
        seen = Seen(monkeypatch)
        render_slot(slot, "claude", {}, view("claude", slot, data=data), NOW, tz=LA)
        weekly = [t for t in seen.texts if "Thu" in t["text"]]
        assert weekly, (minute, [t["text"] for t in seen.texts])
        assert all(t["size"] >= 13 for t in weekly)
        assert all(t["right"] <= slot.x + slot.w - 12 for t in weekly)
        monkeypatch.undo()


@pytest.mark.parametrize("size", sizes_for("claude"))
def test_weekly_reset_never_loses_its_weekday(size, monkeypatch):
    slot = SLOT_CASES[size]
    data = doc_for("claude", NOW)
    data["limits"][1]["resets_at"] = iso(at(NOW, 8, 0, days=3))
    seen = Seen(monkeypatch)
    render_slot(slot, "claude", {}, view("claude", slot, data=data), NOW, tz=LA)
    assert any("Thu" in t["text"] for t in seen.texts), size


def test_the_wide_band_reads_both_reset_lines_at_one_size(monkeypatch):
    slot = SLOT_CASES["wide"]
    data = doc_for("claude", NOW)
    data["limits"][1]["resets_at"] = iso(at(NOW, 8, 30, days=3))
    seen = Seen(monkeypatch)
    render_slot(slot, "claude", {}, view("claude", slot, data=data), NOW, tz=LA)
    lines = [t for t in seen.texts if re.search(r"\d:\d\d (AM|PM)", t["text"])]
    assert len(lines) == 2 and any("Thu" in t["text"] for t in lines)
    assert lines[0]["size"] == lines[1]["size"], [(t["text"], t["size"]) for t in lines]


@pytest.mark.parametrize("block", KINDS)
def test_the_stale_body_line_never_drops_below_twelve_pixels(block, monkeypatch):
    for size in sizes_for(block):
        slot = SLOT_CASES[size]
        for stamp in ("2026-11-30T20:30Z", "2026-12-01T08:30Z"):
            seen = Seen(monkeypatch)
            v = BlockView(block, {}, None, ("stale", stamp), True)
            render_slot(slot, block, {}, v, NOW, tz=LA)
            line = [t for t in seen.texts if re.search(r"\d:\d\d (AM|PM)", t["text"])]
            assert line, (block, size)
            assert all(t["size"] >= 12 for t in line), (block, size, line)
            assert all(t["right"] <= slot.x + slot.w - 12 for t in line)
            monkeypatch.undo()


def _fill(layout, first):
    blocks = [first]
    for slot in SLOTS[layout][1:]:
        blocks.append(
            next(
                b
                for b in ["time", *KINDS]
                if block_fits(b, slot.size) and b not in blocks
            )
        )
    return blocks


FIRST = [
    (layout, block)
    for layout in LAYOUTS
    for block in ["time", *KINDS]
    if block_fits(block, SLOTS[layout][0].size)
]


@pytest.mark.parametrize(("layout", "first"), FIRST)
@pytest.mark.parametrize("stale", [False, True])
def test_every_board_draws_nothing_outside_its_tiles(layout, first, stale):
    blocks = _fill(layout, first)
    board, _ = full_board(layout, blocks, now=LATE)
    old = LATE - timedelta(hours=11, minutes=25)
    views = [
        view(b, s, now=LATE, as_of=old) if stale else worst_view(b, s, LATE)
        for b, s in zip(blocks, SLOTS[layout], strict=True)
    ]
    image = render_board(board, layout, views, LATE, tz=LA).convert("RGB")
    inside = Image.new("L", image.size, 0)
    for s in SLOTS[layout]:
        inside.paste(255, s.box)
    white = Image.new("RGB", image.size, (255, 255, 255))
    outside = Image.composite(white, image, inside)
    assert ImageChops.difference(outside, white).getbbox() is None


def test_calendar_and_claude_times_follow_the_zone_across_dst(monkeypatch):
    la = ZoneInfo("America/Los_Angeles")
    cal, claude = SLOT_CASES["large-456"], SLOT_CASES["large-352"]
    d = datetime
    spring, fall = d(2026, 3, 8, 0, 10, tzinfo=la), d(2026, 11, 1, 0, 10, tzinfo=la)
    cases = [
        (spring, d(2026, 3, 8, 1, 30, tzinfo=la), "1:30", "AM"),
        (spring, d(2026, 3, 8, 3, 30, tzinfo=la), "3:30", "AM"),
        (fall, d(2026, 11, 1, 1, 30, tzinfo=la), "1:30", "AM"),
        (fall, d(2026, 11, 1, 1, 30, fold=1, tzinfo=la), "1:30", "AM"),
        (fall, d(2026, 11, 1, 12, 5, tzinfo=la), "12:05", "PM"),
    ]
    for now, start, digits, suffix in cases:
        data = calendar_data(now)
        data["events"] = [event(start, "Zone check")]
        seen = Seen(monkeypatch)
        v = view("calendar", cal, now=now, data=data)
        render_slot(cal, "calendar", {}, v, now, tz=la)
        shown = [t["text"] for t in seen.texts]
        assert seen.find(digits) and seen.find(suffix), (start, shown)
        monkeypatch.undo()
        # the same instant as a Claude reset, sent in UTC, shows the local time
        utc = start.astimezone(ZoneInfo("UTC"))
        cdata = doc_for("claude", now)
        cdata["limits"][0]["resets_at"] = utc.isoformat()
        seen = Seen(monkeypatch)
        v = view("claude", claude, now=now, data=cdata)
        render_slot(claude, "claude", {}, v, now, tz=la)
        want = f"{digits} {suffix}"
        shown = [t["text"] for t in seen.texts]
        assert any(want in text for text in shown), (want, shown)
        monkeypatch.undo()


@pytest.mark.parametrize("size", [11, 14, 25, 30, 66, 120])
@pytest.mark.parametrize("parts", [("6:45", "PM"), ("12:30", "AM"), ("10:44", "AM")])
def test_pen_clock_and_clock_width_agree(size, parts):
    img = Image.new("RGB", (900, 300), "white")
    pen = Pen(ImageDraw.Draw(img), bundled_font)
    right = pen.clock(20, 20, parts, "black", size, (0, 0, 0))
    assert right - 20 == pytest.approx(pen.clock_width(parts, "black", size))
