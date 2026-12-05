"""The Claude Code block: two usage gauges under a Claude orange header band.

Reads the shown value ``("claude", five_hour, weekly)`` where each gauge is
``(exact percent, reset minute)`` or ``None`` ("No data"). The band is the Claude
orange (dithered), its title white with a solid black outline so it reads on the
dither; the body is the white paper, so every text is black on a flat ink.
Gauge ramp: green under 70 percent used, yellow from 70, red from 90.
"""

from __future__ import annotations

from datetime import UTC, datetime

from nightstand.screens.blocks.common import field, whole, wide
from nightstand.screens.blocks.kit import K, Look, Pen, W, cap, ramp, seg_bar, seg_dial
from nightstand.screens.blocks.tints import T
from nightstand.text import clock12

LABELS = ("5 hours", "Week")
_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


#: How the band title is drawn (see ``Look.title``).
TITLE_STYLE = "outline"


def look(view, slot, context) -> Look:
    return Look(body=W, band=T("claude"), title=TITLE_STYLE)


def _reset(stamp, weekly: bool, tz) -> str | None:
    try:
        when = datetime.strptime(stamp, "%Y-%m-%dT%H:%MZ").replace(tzinfo=UTC)
        when = when.astimezone(tz) if tz is not None else when
        text = clock12(when)
        return f"{_DAYS[when.weekday()]} {text}" if weekly else text
    except (TypeError, ValueError, OverflowError):
        return None


def gauges(view, tz) -> list[tuple[str, int | None, str | None]]:
    """``(label, percent, reset text)`` for the two gauges; percent None is no data."""
    out = []
    for index, label in enumerate(LABELS):
        gauge = field(view.value, index + 1)
        percent = whole(gauge[0]) if isinstance(gauge, tuple) and gauge else None
        stamp = gauge[1] if isinstance(gauge, tuple) and len(gauge) > 1 else None
        if percent is None:
            out.append((label, None, None))
        else:
            out.append(
                (label, min(100, max(0, percent)), _reset(stamp, index == 1, tz))
            )
    return out


def _need(p: Pen, rows, size: int) -> float:
    """Width of the plainest reset line of any gauge at ``size``: the room a dial
    must leave so no reset line drops its weekday or its time."""
    plain = [r[2] for r in rows if r[1] is not None and r[2]]
    return max((p.tw(t, p.font("bold", size)) for t in plain), default=0)


def _pick_common(p: Pen, options, width: float, high: int, low: int):
    """One font size for every line: the largest at which each row has an option
    that fits. Returns ``[(text, font)]`` in row order."""
    for size in range(high, low - 1, -1):
        font = p.font("bold", size)
        chosen = []
        for opts in options:
            fit = next((o for o in opts if p.tw(o, font) <= width), None)
            if fit is None:
                break
            chosen.append((fit, font))
        else:
            return chosen
    return [p.pick(opts, "bold", width, high, low) for opts in options]


def render(draw, tile, view, context) -> None:
    p = Pen(draw, context.fonts)
    ix, iy, iw, ih = tile.ix, tile.iy, tile.iw, tile.ih
    rows = gauges(view, context.tz)
    hz = wide(tile)

    def pct_text(pct) -> str:
        return "--" if pct is None else f"{pct}%"

    def subs(pct, reset) -> tuple[str, ...]:
        """The reset line, long form first, for ``Pen.pick`` to fit."""
        if pct is None:
            return ("No data",)
        if not reset:
            return ("",)
        # Never cut a time: drop "resets", then (on the hour) the ":00". A weekly
        # reset keeps its weekday: without it "8:00 AM" reads as today.
        options = [f"resets {reset}", reset]
        if reset.endswith(":00 AM") or reset.endswith(":00 PM"):
            options.append(reset.replace(":00", "", 1))
        return tuple(options)

    if hz and iw >= 700:
        half = iw / 2
        r = min(ih * 0.92, half * 0.5 - 6)
        if ih > 150:  # the 776x300 slot: leave room for the text
            r = min(r, (half - 225) / 2)
        # Leave room for the plainest reset line ("Thu 8:30 AM") at a readable
        # size, so both gauges read at one size and the weekday stays.
        r = min(r, (half - 42 - _need(p, rows, 18 if ih <= 150 else 20)) / 2)
        picks = _pick_common(
            p,
            [subs(pct, reset) for _, pct, reset in rows],
            half - 2 * r - 42,
            22 if ih > 150 else 20,
            14,
        )
        for i, (lab, pct, _reset_text) in enumerate(rows):
            x0 = ix + i * half
            cx, cy = x0 + r + 6, iy + ih - 6
            seg_dial(p, cx, cy, r, max(14, r * 0.2), pct or 0, ramp(pct or 0))
            pf = p.fit(pct_text(pct), "black", r * 1.2, r * 0.42, 90)
            p.top(cx, cy - cap(pf.size) - 2, pct_text(pct), pf, K, "m")
            tx = x0 + 2 * r + 30
            lf = p.font("black", 30 if ih > 150 else 26)
            p.top(tx, iy + ih * 0.28, lab, lf, K)
            text, rf = picks[i]
            p.top(tx, iy + ih * 0.28 + cap(lf.size) + 10, text, rf, K)
        return
    if not hz and ih >= 300:
        sec = ih / 2
        need = _need(p, rows, 13)  # narrow the dial so "Thu 8:00 AM" fits at 13 px
        for i, (lab, pct, reset) in enumerate(rows):
            y0 = iy + i * sec
            r = min(sec - 40, iw * 0.36, (iw - 24 - need) / 2)
            cx, cy = ix + r + 6, y0 + sec - 30
            seg_dial(p, cx, cy, r, max(14, r * 0.2), pct or 0, ramp(pct or 0))
            pf = p.fit(pct_text(pct), "black", r * 1.2, r * 0.42, 90)
            p.top(cx, cy - cap(pf.size) - 2, pct_text(pct), pf, K, "m")
            tx = ix + 2 * r + 24
            avail = ix + iw - tx
            lf = p.fit(lab, "black", avail, 30, 32, 16)
            p.top(tx, cy - r * 0.62, lab, lf, K)
            text, rf = p.pick(subs(pct, reset), "bold", avail, 22, 13)
            p.top(tx, cy - r * 0.62 + cap(lf.size) + 10, p.clip(text, rf, avail), rf, K)
        return

    off = T("bar_bg")

    def meter(x, y, w, lab, pct, reset, scale, vertical) -> float:
        col = ramp(pct or 0)
        options = subs(pct, reset)
        text = options[0]
        if vertical:
            lf = p.font("bold", int(17 * scale))
            pf = p.font("black", int(28 * scale))
            rf = p.font("bold", int(15 * scale))
            text = text if p.tw(text, rf) <= w else options[-1]
            p.top(x, y + cap(pf.size) - cap(lf.size), lab, lf, K)
            p.top(x + w, y, pct_text(pct), pf, K, "r")
            by = y + cap(pf.size) + int(6 * scale)
            seg_bar(p, x, by, w, int(10 * scale), pct or 0, col, 20, K, off=off)
            p.top(x, by + int(10 * scale) + int(7 * scale), p.clip(text, rf, w), rf, K)
            return by + int(10 * scale) + int(7 * scale) + cap(rf.size) - y
        pf = p.font("black", 26)
        p.top(x, y, pct_text(pct), pf, K)
        tx = x + 66
        lf = p.font("bold", 16)
        text, rf = p.pick(options, "bold", x + w - tx, 14, 12)
        p.top(tx, y - 1, lab, lf, K)
        p.top(tx, y + cap(16) + 5, p.clip(text, rf, x + w - tx), rf, K)
        by = y + cap(26) + 12
        seg_bar(p, x, by, w, 8, pct or 0, col, 20, K, off=off)
        return by + 8 - y

    if hz:  # small row: two columns
        cw = (iw - 16) / 2
        for i, (lab, pct, reset) in enumerate(rows):
            meter(ix + i * (cw + 16), iy + 2, cw, lab, pct, reset, 0.9, True)
    elif ih >= 150:  # small, tall
        h1 = meter(ix, iy + 2, iw, *rows[0], 1.25, True)
        meter(ix, iy + h1 + 22, iw, *rows[1], 1.25, True)
    else:  # small cell
        meter(ix, iy, iw, *rows[0], 1, False)
        meter(ix, iy + ih / 2 + 3, iw, *rows[1], 1, False)
