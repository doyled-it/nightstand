"""The pure slot view builder shared by the frame loop and the hub preview.

``build_views`` reduces each filled slot of a board to its shown value and its
render view. It holds no state: no previous values, no events, no marker.
"""

from __future__ import annotations

from datetime import datetime, tzinfo

from nightstand.boards import shown
from nightstand.boards.layouts import SLOTS
from nightstand.screens.board import BlockView
from nightstand.sources import boarddata
from nightstand.sources.boarddata import BoardData
from nightstand.sources.framecontrol import Board
from nightstand.sources.weather import Forecast


def build_views(
    board: Board,
    now: datetime,
    tz: tzinfo | None,
    board_data: BoardData | None,
    forecast: Forecast | None,
    forecast_at: datetime | None,
) -> tuple[dict[int, shown.ShownValue], list[BlockView | None]]:
    """The shown value (by slot index) and view of every slot, in layout order.

    An empty slot has a ``None`` view and no value.
    """
    values: dict[int, shown.ShownValue] = {}
    views: list[BlockView | None] = []
    for index, slot in enumerate(SLOTS[board.layout]):
        filled = board.slots[index]
        if filled is None:
            views.append(None)
            continue
        doc = boarddata.block_for(board_data, filled.block)
        value = shown.shown_value(
            filled.block,
            filled.options,
            doc,
            now,
            tz=tz,
            rect_size=(slot.w, slot.h),
            forecast=forecast,
            forecast_at=forecast_at,
        )
        values[index] = value
        views.append(
            BlockView(
                filled.block,
                filled.options,
                doc,
                value,
                value[0] == "stale",
                forecast if filled.block == "weather" else None,
            )
        )
    return values, views
