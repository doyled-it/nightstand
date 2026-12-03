"""The calendar block: the next events with their calendar's own color.

Reads the shown value ``("calendar", events, all_day, calendars)`` for the
markers and each calendar's stale flag, and the document for what the value only
hashes (titles) or does not carry (the calendar colors). The events are the ones
``shown.calendar_items`` lists, so the tile and its shown value agree.

Times are 12 hour with AM or PM ("1:30 PM", "8:15 AM"), the suffix small beside
the digits (``Pen.clock``), and an event on a later local
day carries "Tmrw" (on the wide slot after the dot, clear of the chip).
A running event carries a red "Now" chip, one starting within 10 minutes a yellow
"Soon" chip. The first row is drawn inverse (black). A calendar's color is
dithered (``tints``); the all-day strip and the dots use it, a calendar that
has gone stale draws a hollow dot. Event titles are private: never logged, cut
with an ellipsis, and the all-day line is the only place a title reaches a band.
The upcoming day bar of the mockup is not drawn: it needs the clock, and the
shown value changes only at the markers.
"""

from __future__ import annotations

import math

from nightstand.boards.shown import (
    CALENDAR_EMPTY,
    Event,
    calendar_event_count,
    calendar_items,
    event_id,
    is_later_day,
)
from nightstand.screens.blocks.common import field
from nightstand.screens.blocks.kit import K, Look, Pen, R, W, Y, cap
from nightstand.screens.blocks.tints import T
from nightstand.text import clock12_parts

_ALL_DAY_META = 26
#: Clear space between a row's clock and its dot, and the dot radius.
CLOCK_GAP = 5
DOT_R = 8


def widest_clock(p: Pen, size: float) -> float:
    """The widest ``Pen.clock`` at ``size`` over every 12 hour time ("10:44 AM")."""
    return max(
        p.clock_width((f"{h}:{m:02d}", s), "black", size)
        for h in range(1, 13)
        for m in range(60)
        for s in ("AM", "PM")
    )


def _data(view) -> dict:
    data = view.doc.data if view.doc is not None else None
    if not isinstance(data, dict):
        raise ValueError("no calendar data")
    return data


def _items(view, slot, context):
    return calendar_items(_data(view), view.options, context.now, (slot.w, slot.h))


def _is_wide(slot) -> bool:
    return slot.w >= 700 and slot.h < 160


def _short(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _no_calendars(view) -> bool:
    return view.value == CALENDAR_EMPTY


def look(view, slot, context) -> Look:
    meta = None
    if _is_wide(slot) and not _no_calendars(view):
        items = _items(view, slot, context)
        if items.all_day:
            first = items.all_day[0]
            lead = "Tmrw all day" if _later(first, context, view) else "All day"
            meta = _short(f"{lead}: {first.title}", _ALL_DAY_META)
    return Look(band=T("band_calendar"), meta=meta)


def _calendars(view, data: dict) -> dict[str, tuple[str | None, bool]]:
    """Each linked calendar's color hex (or None) and whether it is stale.

    Read from the shown value (already one entry per id, the first in sorted
    order); a value that is not that shape falls back to the document the same way.
    """
    out: dict[str, tuple[str | None, bool]] = {}
    entries = field(view.value, 3)
    if not isinstance(entries, tuple):
        raw = data.get("calendars")
        entries = tuple(
            (i.get("id"), i.get("color"), i.get("stale"))
            for i in (raw if isinstance(raw, list) else [])
            if isinstance(i, dict) and isinstance(i.get("id"), str)
        )
    for entry in entries:
        if isinstance(entry, tuple) and len(entry) == 3 and isinstance(entry[0], str):
            color = entry[1] if isinstance(entry[1], str) else None
            out.setdefault(entry[0], (color, entry[2] is True))
    return out


def _later(event: Event, context, view=None) -> bool:
    """Whether ``event`` is on a later local day, read from the shown value.

    The all-day keys (value index 2) carry the flag; a value that lacks the event
    falls back to the clock, the way ``is_later_day`` computes it for the key.
    """
    keys = field(view.value, 2) if view is not None else None
    if isinstance(keys, tuple):
        for key in keys:
            if isinstance(key, tuple) and len(key) == 4 and key[:3] == event_id(event):
                return key[3] is True
    return is_later_day(event.start, context.now, context.tz)


def _markers(view, events: tuple[Event, ...], context) -> list[str | None]:
    marked = field(view.value, 1)
    if isinstance(marked, tuple) and len(marked) == len(events):
        try:
            return [m[4] for m in marked]
        except (TypeError, IndexError):
            pass
    out = []
    for event in events:
        if event.start <= context.now:
            out.append("now")
        else:
            soon = (event.start - context.now).total_seconds() <= 600
            out.append("soon" if soon else None)
    return out


def _clock(event: Event, context) -> tuple[str, str]:
    """``("1:30", "PM")`` for the event start in the frame's zone."""
    start = event.start.astimezone(context.tz) if context.tz else event.start
    return clock12_parts(start)


def _days(view, events: tuple[Event, ...], context) -> list[bool]:
    """Whether each visible event is on a later local day, from the shown value."""
    marked = field(view.value, 1)
    if isinstance(marked, tuple) and len(marked) == len(events):
        try:
            return [m[3] is True for m in marked]
        except (TypeError, IndexError):
            pass
    return [is_later_day(e.start, context.now, context.tz) for e in events]


def render(draw, tile, view, context) -> None:
    p = Pen(draw, context.fonts)
    ix, iy, iw, ih, ink = tile.ix, tile.iy, tile.iw, tile.ih, tile.ink
    slot = tile.slot
    if _no_calendars(view):
        word = "No calendars yet"
        f = p.fit(word, "black", iw - 16, ih * 0.3, 40, 14)
        p.top(ix + iw / 2, iy + (ih - cap(f.size)) / 2, word, f, ink, "m")
        return
    data = _data(view)
    items = calendar_items(data, view.options, context.now, (slot.w, slot.h))
    calendars = _calendars(view, data)
    markers = _markers(view, items.visible, context)
    days = _days(view, items.visible, context)
    wide = _is_wide(slot)

    def dot(cx, cy, r, calendar, on_black) -> None:
        hex_, stale = calendars.get(calendar, (None, False))
        fill = W if stale else context.tints.color(hex_)
        p.circle(cx, cy, r, fill=fill, outline=W if on_black else K, width=2)

    def chip_width(pen, marker) -> int:
        word = "Now" if marker == "now" else "Soon"
        return int(pen.tw(word, pen.font("black", 17))) + 18

    def chip(x, y, marker, align="l") -> int:
        if marker == "now":
            return p.pill(x, y, "Now", p.font("black", 17), R, W, padx=9, h=26, a=align)
        return p.pill(
            x, y, "Soon", p.font("black", 17), Y, K, padx=9, h=26, outline=K, a=align
        )

    y = iy
    if not wide and items.all_day:
        first = items.all_day[0]
        hex_, _ = calendars.get(first.calendar, (None, False))
        d = p.d
        d.rounded_rectangle(
            [ix, y, ix + iw - 1, y + 28],
            8,
            fill=context.tints.light(hex_),
            outline=K,
            width=2,
        )
        dot(ix + 16, y + 14, 7, first.calendar, False)
        extra = f" +{len(items.all_day) - 1}" if len(items.all_day) > 1 else ""
        font = p.font("bold", 19)
        lead = "Tmrw all day" if _later(first, context, view) else "All day"
        label = p.clip(f"{lead}: {first.title}", font, iw - 44 - p.tw(extra, font))
        d.text(
            (ix + 32, y + 14 + cap(19) / 2),
            label + extra,
            font=font,
            fill=K,
            anchor="ls",
        )
        y += 36

    if not items.visible:
        word = "No events" if not items.all_day else "Nothing else"
        f = p.fit(word, "black", iw, ih * 0.3, 40, 14)
        top = y + (iy + ih - y - cap(f.size)) / 2
        p.top(ix + iw / 2, top, word, f, ink, "m")
        return

    if wide:
        n = 3
        cw = (iw - 2 * 10) / n
        for i, event in enumerate(items.visible[:n]):
            x0 = ix + i * (cw + 10)
            inverse = i == 0
            col = W if inverse else K
            if inverse:
                p.d.rounded_rectangle([x0, iy, x0 + cw - 1, iy + ih - 1], 8, fill=K)
            top = iy + (ih - (cap(30) + 9 + cap(24))) / 2
            stamp = _clock(event, context)
            dx = p.clock(x0 + 10, top, stamp, "black", 30, col) + 18
            dot(dx, top + cap(30) / 2, DOT_R, event.calendar, inverse)
            right = x0 + cw - 10
            chip_left = right
            if markers[i]:
                chip_left = right - chip_width(p, markers[i])
            tf = p.font("bold", 15)
            if days[i]:
                end = dx + 14 + p.tw("Tmrw", tf)
                if markers[i] and end + 8 > chip_left:
                    # a chip would cover it: stack "Tmrw" over the time as the
                    # large rows do
                    p.top(x0 + 10, top - cap(15) - 4, "Tmrw", tf, col)
                else:
                    p.mid(dx + 14, top + cap(30) / 2, "Tmrw", tf, col)
            if markers[i]:
                right -= chip(right, top - 2, markers[i], "r") + 8
            nf = p.fit(event.title, "bold", cw - 20, 24, 24, 13)
            p.top(x0 + 10, top + cap(30) + 9, p.clip(event.title, nf, cw - 20), nf, col)
        return

    # The dot and the title start clear of the widest clock the font can draw.
    dot_x = 10 + widest_clock(p, 25) + CLOCK_GAP + DOT_R
    title_x = dot_x + DOT_R + 10
    cols = 2 if iw >= 700 else 1
    per = math.ceil(calendar_event_count((slot.w, slot.h)) / cols)
    area = iy + ih - y
    rh = min(60, area // per)
    cw = (iw - 16 * (cols - 1)) / cols
    for i, event in enumerate(items.visible[: per * cols]):
        col_i, row = divmod(i, per)
        x0 = ix + col_i * (cw + 16)
        y0 = y + row * rh
        mid = y0 + (rh - 4) / 2
        inverse = i == 0
        col = W if inverse else K
        if inverse:
            p.d.rounded_rectangle([x0, y0, x0 + cw - 1, y0 + rh - 4], 9, fill=K)
        stamp = _clock(event, context)
        if days[i]:  # a small "Tmrw" over the time
            p.top(x0 + 10, mid - 17, "Tmrw", p.font("bold", 14), col)
            p.clock(x0 + 10, mid - 3, stamp, "black", 25, col)
        else:
            p.clock(x0 + 10, mid, stamp, "black", 25, col, mid=True)
        dot(x0 + dot_x, mid, DOT_R, event.calendar, inverse)
        right = x0 + cw - 10
        if markers[i]:
            right -= chip(right, mid - 13, markers[i], "r") + 6
        avail = right - (x0 + title_x)
        nf = p.fit(event.title, "bold", avail, 30, 26, 14)
        p.mid(x0 + title_x, mid, p.clip(event.title, nf, avail), nf, col)
