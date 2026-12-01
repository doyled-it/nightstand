"""Slot rectangles in panel pixels for each layout.

The numbers are the approved mockup's geometry (``layouts.js``): a 12 px margin
and 12 px gaps on the 800x480 panel. ``Slot.box`` is ``(left, top, right,
bottom)`` with right and bottom exclusive, the shape ``display.plan_redraw``
takes.
"""

from __future__ import annotations

from typing import NamedTuple

from nightstand.boards.spec import LAYOUTS as SIZES

PANEL_SIZE = (800, 480)


class Slot(NamedTuple):
    size: str
    x: int
    y: int
    w: int
    h: int

    @property
    def box(self) -> tuple[int, int, int, int]:
        return (self.x, self.y, self.x + self.w, self.y + self.h)


def _rects(rows: list[tuple[int, int, int, int]], layout: str) -> tuple[Slot, ...]:
    return tuple(Slot(size, *r) for size, r in zip(SIZES[layout], rows, strict=True))


SLOTS: dict[str, tuple[Slot, ...]] = {
    "focus": _rects(
        [
            (12, 12, 776, 300),
            (12, 324, 185, 144),
            (209, 324, 185, 144),
            (406, 324, 185, 144),
            (603, 324, 185, 144),
        ],
        "focus",
    ),
    "one-big-four": _rects(
        [
            (12, 12, 456, 456),
            (480, 12, 308, 105),
            (480, 129, 308, 105),
            (480, 246, 308, 105),
            (480, 363, 308, 105),
        ],
        "one-big-four",
    ),
    "six": _rects(
        [
            (12, 12, 250, 222),
            (274, 12, 250, 222),
            (536, 12, 250, 222),
            (12, 246, 250, 222),
            (274, 246, 250, 222),
            (536, 246, 250, 222),
        ],
        "six",
    ),
    "two-wide-four": _rects(
        [
            (12, 12, 776, 150),
            (12, 174, 776, 150),
            (12, 336, 185, 132),
            (209, 336, 185, 132),
            (406, 336, 185, 132),
            (603, 336, 185, 132),
        ],
        "two-wide-four",
    ),
    "dense": _rects(
        [
            (12, 12, 352, 456),
            (376, 12, 200, 144),
            (588, 12, 200, 144),
            (376, 168, 200, 144),
            (588, 168, 200, 144),
            (376, 324, 200, 144),
            (588, 324, 200, 144),
        ],
        "dense",
    ),
}
