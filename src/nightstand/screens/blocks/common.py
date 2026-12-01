"""Small helpers the block modules share."""

from __future__ import annotations

from nightstand.boards.shown import ShownValue


def wide(tile) -> bool:
    """A horizontal slot: much wider than tall."""
    return tile.slot.w > 1.5 * tile.slot.h


def field(value: ShownValue, index: int):
    """``value[index]`` when the shown value is a long enough tuple, else None."""
    if isinstance(value, tuple) and len(value) > index:
        return value[index]
    return None


def whole(value) -> int | None:
    """An int for a number the reducer gave (never bool, never huge), else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value) if abs(value) < 1e9 else None
