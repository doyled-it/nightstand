"""The calendar block: the next events with their calendar's own color.

Reads the shown value ``("calendar", events, all_day, calendars)`` for the
markers and each calendar's stale flag, and the document for what the value only
hashes (titles) or does not carry (the calendar colors). The events are the ones
``shown.calendar_items`` lists, so the tile and its shown value agree.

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

from nightstand.boards.shown import Event, calendar_event_count, calendar_items
from nightstand.screens.blocks.common import field
from nightstand.screens.blocks.kit import K, Look, Pen, R, W, Y, cap
from nightstand.screens.blocks.tints import T
from nightstand.text import clock_time

_ALL_DAY_META = 26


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


def look(view, slot, context) -> Look:
    meta = None
    if _is_wide(slot):
        items = _items(view, slot, context)
        if items.all_day:
            meta = _short(f"All day: {items.all_day[0].title}", _ALL_DAY_META)
    return Look(band=T("band_calendar"), meta=meta)


def _calendars(data: dict) -> dict[str, tuple[str | None, bool]]:
    """Each linked calendar's color hex (or None) and whether it is stale."""
    out: dict[str, tuple[str | None, bool]] = {}
    raw = data.get("calendars")
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            color = item.get("color")
            out[item["id"]] = (
                color if isinstance(color, str) else None,
                item.get("stale") is True,
            )
    return out


def _markers(view, events: tuple[Event, ...], context) -> list[str | None]:
    marked = field(view.value, 1)
    if isinstance(marked, tuple) and len(marked) == len(events):
        try:
            return [m[3] for m in marked]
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


def _clock(event: Event, context) -> str:
    start = event.start.astimezone(context.tz) if context.tz else event.start
    return clock_time(start)


def render(draw, tile, view, context) -> None:
    p = Pen(draw, context.fonts)
    ix, iy, iw, ih, ink = tile.ix, tile.iy, tile.iw, tile.ih, tile.ink
    slot = tile.slot
    data = _data(view)
    items = calendar_items(data, view.options, context.now, (slot.w, slot.h))
    calendars = _calendars(data)
    markers = _markers(view, items.visible, context)
    wide = _is_wide(slot)

    def dot(cx, cy, r, calendar, on_black) -> None:
        hex_, stale = calendars.get(calendar, (None, False))
        fill = W if stale else context.tints.color(hex_)
        p.circle(cx, cy, r, fill=fill, outline=W if on_black else K, width=2)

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
        label = p.clip(f"All day: {first.title}", font, iw - 44 - p.tw(extra, font))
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
            tf = p.font("black", 30)
            top = iy + (ih - (cap(30) + 9 + cap(24))) / 2
            stamp = _clock(event, context)
            p.top(x0 + 10, top, stamp, tf, col)
            dot(
                x0 + 10 + p.tw(stamp, tf) + 18,
                top + cap(30) / 2,
                8,
                event.calendar,
                inverse,
            )
            right = x0 + cw - 10
            if markers[i]:
                right -= chip(right, top - 2, markers[i], "r") + 8
            nf = p.fit(event.title, "bold", cw - 20, 24, 24, 13)
            p.top(x0 + 10, top + cap(30) + 9, p.clip(event.title, nf, cw - 20), nf, col)
        return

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
        p.mid(x0 + 10, mid, _clock(event, context), p.font("black", 25), col)
        dot(x0 + 104, mid, 8, event.calendar, inverse)
        right = x0 + cw - 10
        if markers[i]:
            right -= chip(right, mid - 13, markers[i], "r") + 6
        avail = right - (x0 + 122)
        nf = p.fit(event.title, "bold", avail, 30, 26, 14)
        p.mid(x0 + 122, mid, p.clip(event.title, nf, avail), nf, col)
