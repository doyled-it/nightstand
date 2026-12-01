"""The 3D printer block: progress ring, state word, time left or how long ago.

Reads the shown value ``("printer", state, percent, minutes_left, age, online,
urgent)`` (percent in 10 percent steps, minutes in 15 minute steps, age a coarse
bucket such as ``m30``, ``h3``, ``d2``). Colors: printing blue, paused yellow,
finished green with a check, failed a red tile, idle an empty ring. A printer
that is not online reads "Offline" whatever its last state was.

The job name is personal data. It is drawn only on a large slot, from the
document (the shown value has no name), and is never logged.
"""

from __future__ import annotations

from nightstand.screens.blocks.common import field, whole, wide
from nightstand.screens.blocks.kit import (
    B,
    G,
    K,
    Look,
    Pen,
    R,
    W,
    Y,
    cap,
    check_mark,
    layers,
    ring,
)
from nightstand.screens.blocks.tints import T

_STATES = {
    "idle": "Idle",
    "printing": "Printing",
    "paused": "Paused",
    "finished": "Finished",
    "failed": "Failed",
}
_NAME_MAX = 60


def _state(view) -> str:
    if field(view.value, 5) is not True:
        return "offline"
    state = field(view.value, 1)
    return state if state in _STATES else "unknown"


def look(view, slot, context) -> Look:
    body = R if _state(view) == "failed" else W
    return Look(body=body, band=T("band_printer"))


def ago(bucket) -> str | None:
    """How long ago, from the shown value's age bucket."""
    if not isinstance(bucket, str) or len(bucket) < 2 or not bucket[1:].isdigit():
        return None
    n = int(bucket[1:])
    if bucket[0] == "m":
        return "Just now" if n < 15 else f"{n} min ago"
    if bucket[0] == "h":
        return f"{n} h ago"
    if bucket[0] == "d":
        return f"{n} d ago"
    return None


def left(minutes) -> str | None:
    n = whole(minutes)
    if n is None or n < 0:
        return None
    if n < 15:
        return "Under 15 min left"
    hours, rest = divmod(n, 60)
    if hours and rest:
        return f"{hours} h {rest} min left"
    return f"{hours} h left" if hours else f"{rest} min left"


def _job_name(view, tile) -> str | None:
    """The job name, on a large slot only (a large slot is at least 250 px tall)."""
    if tile.slot.h < 250:
        return None
    data = view.doc.data if view.doc is not None else None
    name = data.get("name") if isinstance(data, dict) else None
    return name.strip()[:_NAME_MAX] if isinstance(name, str) and name.strip() else None


def render(draw, tile, view, context) -> None:
    p = Pen(draw, context.fonts)
    ix, iy, iw, ih, ink, body = tile.ix, tile.iy, tile.iw, tile.ih, tile.ink, tile.body
    state = _state(view)
    word = "Offline" if state == "offline" else _STATES.get(state, "Unknown")
    percent = whole(field(view.value, 2))
    pct = 100 if state == "finished" else min(100, max(0, percent or 0))
    col = {"printing": B, "paused": Y, "finished": G}.get(state)
    when = ago(field(view.value, 4))
    sub = {
        "idle": "Ready",
        "printing": left(field(view.value, 3)) or "Printing",
        "paused": left(field(view.value, 3)) or "Paused",
        "finished": when or "Done",
        "failed": when or "Stopped",
        "offline": "No link",
        "unknown": "No report",
    }[state]
    show_pct = state in ("printing", "paused") and percent is not None
    name = (
        _job_name(view, tile)
        if state in ("printing", "paused", "finished", "failed")
        else None
    )
    th = max(8, int(min(ih, iw) * 0.085))
    glyph_ink = ink if state != "failed" else W

    def center(cx, cy, r):
        if state == "finished":
            check_mark(p, cx, cy, r * 1.15, K)
        elif show_pct:
            txt = f"{pct}%"
            f = p.fit(txt, "black", r * 1.55, r * 0.8, 80)
            p.mid(cx, cy, txt, f, ink, "m")

    glyph_col = col if col not in (None, K) else (W if state == "failed" else K)
    layer_pct = pct if state in ("printing", "paused", "finished") else 0
    if wide(tile):
        r = max(40, min(ih / 2, 118))
        ring(p, ix + r + 2, iy + ih / 2, r, th, pct if col else 0, col, body, center)
        tx = ix + 2 * r + 24
        avail = ix + iw - tx - (iw * 0.2 if iw > 500 else 0)
        wf = p.fit(word, "black", avail, ih * 0.4, 90)
        sf = p.fit(sub, "bold", avail, 26, 26, 14)
        parts = [(word, wf)]
        if name:
            nf = p.font("bold", 28)
            parts.append((p.clip(name, nf, avail), nf))
        parts.append((p.clip(sub, sf, avail), sf))
        gaps = 12
        total = sum(cap(f.size) for _, f in parts) + gaps * (len(parts) - 1)
        y = iy + (ih - total) / 2
        for s, f in parts:
            p.top(tx, y, s, f, ink)
            y += cap(f.size) + gaps
        if iw > 500:
            gw = iw * 0.14
            layers(
                p,
                ix + iw - gw - 4,
                iy + 6,
                gw,
                ih - 12,
                layer_pct,
                glyph_col,
                glyph_ink,
            )
        return
    if ih >= 170:
        need = 150 if ih > 250 else 76
        r = min(iw * 0.5 - 4, (ih - need) / 2, 125)
        ring(p, ix + r + 2, iy + r + 2, r, th, pct if col else 0, col, body, center)
        if iw - 2 * r > 90:
            gw = iw - 2 * r - 30
            layers(
                p,
                ix + 2 * r + 24,
                iy + 4,
                min(gw, 150),
                2 * r,
                layer_pct,
                glyph_col,
                glyph_ink,
            )
        y = iy + 2 * r + (16 if ih > 250 else 10)
        wf = p.fit(word, "black", iw, 60 if ih > 250 else 32, 80, 14)
        p.top(ix, y, word, wf, ink)
        y += cap(wf.size) + 10
        if name:
            nf = p.fit(name, "bold", iw, 28, 28, 14)
            p.top(ix, y, p.clip(name, nf, iw), nf, ink)
            y += cap(nf.size) + 10
        sf = p.fit(sub, "bold", iw, 34 if ih > 250 else 24, 34 if ih > 250 else 24, 13)
        p.top(ix, y, p.clip(sub, sf, iw), sf, ink)
        return
    # small, short: ring left, words right
    r = min(ih / 2, iw * 0.2, 60)
    ring(
        p,
        ix + r + 2,
        iy + ih / 2,
        r,
        max(7, int(r * 0.26)),
        pct if col else 0,
        col,
        body,
        center,
    )
    tx = ix + 2 * r + 14
    avail = ix + iw - tx
    wf = p.fit(word, "black", avail, 30, 30, 15)
    sf = p.font("bold", 15)
    for cand in (sub, sub.replace(" left", ""), sub.split(", ")[-1]):
        trial = p.fit(cand, "bold", avail, 21, 21, 15)
        sf, sub = trial, cand
        if p.tw(cand, trial) <= avail:
            break
    total = cap(wf.size) + 10 + cap(sf.size)
    y = iy + (ih - total) / 2
    p.top(tx, y, word, wf, ink)
    p.top(tx, y + cap(wf.size) + 10, p.clip(sub, sf, avail), sf, ink)
