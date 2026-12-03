"""The garage block: a house front with the door, and the state word.

Reads the shown value ``("garage", state, obstruction, lockout, link_up)``. An
open door turns the tile yellow (headlights show in the dark opening); an
obstruction turns it red. The door's age ("for 3 h") is not in the shown value,
so it is not drawn.
"""

from __future__ import annotations

from nightstand.screens.blocks.common import field, wide
from nightstand.screens.blocks.kit import Look, Pen, R, Y, cap, house_door
from nightstand.screens.blocks.tints import T

_WORDS = {
    "closed": "Closed",
    "open": "Open",
    "opening": "Opening",
    "closing": "Closing",
}
#: The line under the word, long form first; a narrow tile takes the short one.
_SUBS = {
    "closed": ("Door down", "Down"),
    "open": ("Door up", "Up"),
    "opening": ("Moving", "Moving"),
    "closing": ("Moving", "Moving"),
}


def _state(view) -> str:
    state = field(view.value, 1)
    return state if state in _WORDS else "unknown"


def _subs(view) -> tuple[str, str]:
    if field(view.value, 2) is True:
        return ("Obstructed", "Blocked")
    if field(view.value, 3) is True:
        return ("Locked out", "Locked")
    if field(view.value, 4) is False:
        return ("No link", "No link")
    return _SUBS.get(_state(view), ("No door data", "No data"))


def look(view, slot, context) -> Look:
    if field(view.value, 2) is True:
        return Look(body=R, band=T("band_garage"))
    if _state(view) == "open":
        return Look(body=Y, band=T("band_garage"))
    return Look(band=T("band_garage"))


def render(draw, tile, view, context) -> None:
    p = Pen(draw, context.fonts)
    ix, iy, iw, ih, ink, body = tile.ix, tile.iy, tile.iw, tile.ih, tile.ink, tile.body
    state = _state(view)
    word = _WORDS.get(state, "Unknown")
    subs = _subs(view)
    glyph = state if state in _WORDS else "closed"
    if not wide(tile) and ih >= 190:
        gw = min(iw * 0.62, ih * 0.5)
        house_door(p, ix, iy, gw, gw * 0.86, glyph, body)
        y = iy + gw * 0.86 + 14
        wf = p.fit(word, "black", iw, ih * 0.22, 100)
        p.top(ix, y, word, wf, ink)
        sub, sf = p.pick(subs, "bold", iw, 38, 16)
        p.top(ix, y + cap(wf.size) + 12, p.clip(sub, sf, iw), sf, ink)
        return
    gh = min(ih, iw * 0.4)
    gw = gh * 1.16
    house_door(p, ix, iy + (ih - gh) / 2, gw, gh, glyph, body)
    tx = ix + gw + 16
    avail = ix + iw - tx
    wf = p.fit(word, "black", avail, ih * 0.5, 110)
    sub, sf = p.pick(subs, "bold", avail, 36 if ih > 100 else 22)
    total = cap(wf.size) + 12 + cap(sf.size)
    p.top(tx, iy + (ih - total) / 2, word, wf, ink)
    p.top(
        tx,
        iy + (ih - total) / 2 + cap(wf.size) + 12,
        p.clip(sub, sf, avail),
        sf,
        ink,
    )
