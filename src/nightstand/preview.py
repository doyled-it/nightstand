"""The pure board preview entry the hub pins.

``render_preview`` draws a draft board exactly as the frame would, from data the
caller already holds. It reads no config, no disk outside the installed package
(fonts) and makes no network call: the caller supplies the decoded
``board-data.json``, the decoded Open-Meteo response and the clock. It writes no
state. The hub's ``snaphouse-board-preview`` service is the one caller.

``render_revision`` is a digest of the files that decide how a board looks, so
the hub's pin check can tell a render change from an unrelated one.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, tzinfo
from pathlib import Path
from urllib.parse import urlencode

from PIL import Image

from nightstand.boards.views import build_views
from nightstand.palette import simulate_panel
from nightstand.screens.board import render_board
from nightstand.sources import boarddata, framecontrol, weather

#: Paths inside the package that decide the look of a board. ``render_revision``
#: hashes every ``.py`` and ``.ttf`` file under them.
REVISION_PATHS: tuple[str, ...] = (
    "screens",
    "boards",
    "palette.py",
    "text.py",
    "fonts",
    "preview.py",
    "sources/weather.py",
    "sources/boarddata.py",
    "sources/framecontrol.py",
)

_ROOT = Path(__file__).resolve().parent
_REVISION_SUFFIXES = {".py", ".ttf"}


class PreviewError(ValueError):
    """The draft does not parse as a board."""


@dataclass(frozen=True)
class PreviewResult:
    """The muted-panel image and, per slot, ``"live"``, ``"stale"`` or ``"none"``."""

    image: Image.Image
    slots: tuple[str, ...]


def render_preview(
    draft: dict,
    board_data: object | None,
    forecast: object | None,
    now: datetime,
    tz: tzinfo | None,
) -> PreviewResult:
    """Render ``draft`` (``{"layout", "slots"}``) as the frame would draw it now.

    ``board_data`` is the decoded ``board-data.json`` and ``forecast`` the decoded
    Open-Meteo response; either may be ``None`` (every data tile then draws its
    no-data look). ``now`` is aware. Raises ``PreviewError`` for a draft that does
    not parse.
    """
    if not isinstance(draft, dict):
        raise PreviewError("The board draft is not valid.")
    board = framecontrol.parse_board({**draft, "id": "preview", "name": "Preview"})
    if board is None:
        raise PreviewError("The board draft is not valid.")
    _check_fit(draft, board)
    parsed_data = boarddata.parse_board_data(board_data)
    parsed_forecast = _forecast(forecast, now)
    values, views = build_views(
        board,
        now,
        tz,
        parsed_data,
        parsed_forecast,
        now if parsed_forecast is not None else None,
    )
    image = simulate_panel(render_board(board, board.layout, views, now, tz=tz))
    states = tuple(
        "none"
        if view is None
        else "stale"
        if values[index][0] == "stale"
        else "live"
        for index, view in enumerate(views)
    )
    return PreviewResult(image=image, slots=states)


def _check_fit(draft: dict, board: framecontrol.Board) -> None:
    """``parse_board`` empties a slot it cannot use; a draft must not rely on that."""
    raw = draft.get("slots")
    if not isinstance(raw, list):
        raise PreviewError("The board draft is not valid.")
    for given, parsed in zip(raw, board.slots, strict=True):
        if given is not None and parsed is None:
            raise PreviewError("A block does not fit its slot.")


def _forecast(raw: object, now: datetime) -> weather.Forecast | None:
    if not isinstance(raw, dict):
        return None
    try:
        return weather.parse_forecast(raw, now)
    except (
        AttributeError, TypeError, ValueError, KeyError, IndexError, ArithmeticError
    ):
        return None


def forecast_url(latitude: float, longitude: float, timezone: str | None) -> str:
    """The Open-Meteo URL the frame would request, for a caller that fetches it."""
    query = urlencode(weather.forecast_params(latitude, longitude, timezone))
    return f"{weather.FORECAST_URL}?{query}"


def render_revision() -> str:
    """Hex SHA-256 over the render-relevant source files and fonts of this install."""
    digest = hashlib.sha256()
    files: list[Path] = []
    for rel in REVISION_PATHS:
        path = _ROOT / rel
        if path.is_file():
            files.append(path)
        else:
            files.extend(
                p
                for p in path.rglob("*")
                if p.is_file()
                and p.suffix in _REVISION_SUFFIXES
                and "__pycache__" not in p.parts
            )
    for path in sorted(files, key=lambda p: p.relative_to(_ROOT).as_posix()):
        digest.update(path.relative_to(_ROOT).as_posix().encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()
