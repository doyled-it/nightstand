"""Render full-board sample PNGs from invented data (no hardware, no network).

Usage: uv run python scripts/render_board_samples.py OUT_DIR

Writes each board as a six-color PNG and a ``-panel`` PNG that reads like the
reflective panel. The documents come from ``tests/blocksamples.py``.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))

from datetime import timedelta  # noqa: E402

from blocksamples import LA, NOW, full_board, view  # noqa: E402
from nightstand.palette import simulate_panel  # noqa: E402
from nightstand.screens.board import render_board  # noqa: E402

ALL = ["calendar", "time", "weather", "garage", "litter", "printer", "claude"]
BOARDS = {
    "dense-all": ("dense", ALL),
    "dense-temp": (
        "dense",
        ["calendar", "time", "weather", "temp", "garage", "printer", "claude"],
    ),
    "focus": ("focus", ["calendar", "time", "weather", "printer", "claude"]),
    "one-big-four": (
        "one-big-four",
        ["calendar", "time", "weather", "printer", "claude"],
    ),
    "six": ("six", ["time", "weather", "temp", "garage", "litter", "claude"]),
    "two-wide-four": (
        "two-wide-four",
        ["calendar", "printer", "time", "weather", "claude", "garage"],
    ),
}


def stale_board():
    """The one-big-four board with the printer and Claude tiles gone stale: the
    last values stay under the yellow strip."""
    from blocksamples import SLOTS, board_of

    blocks = ["calendar", "time", "weather", "printer", "claude"]
    board = board_of("one-big-four", blocks)
    old = NOW - timedelta(minutes=31)
    views = [
        view(b, s, as_of=old if b in ("printer", "claude") else None)
        for b, s in zip(blocks, SLOTS["one-big-four"], strict=True)
    ]
    return board, views


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    board, views = stale_board()
    image = render_board(board, "one-big-four", views, NOW, tz=LA)
    image.save(out / "stale.png")
    simulate_panel(image).save(out / "stale-panel.png")
    print(out / "stale.png")
    for name, (layout, blocks) in BOARDS.items():
        board, views = full_board(layout, blocks)
        image = render_board(board, layout, views, NOW, tz=LA)
        image.save(out / f"{name}.png")
        simulate_panel(image).save(out / f"{name}-panel.png")
        print(out / f"{name}.png")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
