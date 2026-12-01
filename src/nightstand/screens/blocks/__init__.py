"""The block looks: one module per block type.

Each block module exposes ``look(view, slot, context)``, how its tile is dressed
(body color, header tint, plate), and ``render(draw, tile, view, context)``, what
is drawn in the tile. ``board.render_board`` draws the tile and then calls the
renderer, and falls back to the stale look when either raises.
"""

from __future__ import annotations

from nightstand.screens.blocks import (
    calendar,
    claude,
    garage,
    litter,
    printer,
    temp,
    weather,
)

_MODULES = {
    "weather": weather,
    "temp": temp,
    "calendar": calendar,
    "garage": garage,
    "litter": litter,
    "printer": printer,
    "claude": claude,
}

BLOCK_RENDERERS = {name: module.render for name, module in _MODULES.items()}
BLOCK_LOOKS = {name: module.look for name, module in _MODULES.items()}
