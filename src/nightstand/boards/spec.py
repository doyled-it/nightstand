"""The board tables the hub owns, copied here and pinned by a test.

``tests/fixtures/boardspec-table.json`` is a byte copy of the hub's fixture
(``tests/python/fixtures/boardspec-table.json`` in snaphouse). ``test_boards_spec``
asserts this module equals it, so a drift between the two repos fails CI.
"""

from __future__ import annotations

LAYOUTS: dict[str, tuple[str, ...]] = {
    "focus": ("large", "small", "small", "small", "small"),
    "one-big-four": ("large", "small", "small", "small", "small"),
    "six": ("small",) * 6,
    "two-wide-four": ("wide", "wide", "small", "small", "small", "small"),
    "dense": ("large",) + ("small",) * 6,
}

#: The slot sizes each block fits.
BLOCKS: dict[str, tuple[str, ...]] = {
    "time": ("large", "wide", "small"),
    "weather": ("large", "wide", "small"),
    "temp": ("large", "wide", "small"),
    "calendar": ("large", "wide"),
    "garage": ("large", "wide", "small"),
    "litter": ("large", "wide", "small"),
    "printer": ("large", "wide", "small"),
    "claude": ("large", "wide", "small"),
}

LIMITS: dict[str, int] = {
    "boards_max": 12,
    "board_name_max": 40,
    "calendars_max": 6,
    "schedule_max": 14,
    "gap_default": 5,
    "gap_min": 5,
    "gap_max": 60,
    "gap_step": 5,
    "alternate_min": 5,
    "alternate_max": 240,
    "alternate_step": 5,
    "show_now_hold_minutes": 10,
}


def block_fits(block: str, size: str) -> bool:
    """Whether ``block`` may sit in a slot of ``size``."""
    return size in BLOCKS.get(block, ())
