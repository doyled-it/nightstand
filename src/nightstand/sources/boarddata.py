"""The hub's board-data file.

The hub's ``snaphouse-boards`` service publishes ``board-data.json`` (served at
``/board-data.json``): one ``{"as_of", "stale_after_s", "data"}`` envelope per
block. The frame reads it every 30 seconds only while a board is on screen or
due within two minutes, and never otherwise. The shape is pinned in the hub's
``docs/cross-repo-features.md`` ("Board data file").

Nothing here raises. A failed fetch keeps the last document, so every block
simply ages into the stale look; it never blanks. Staleness is judged on the
frame: a block is stale when ``now - as_of > stale_after_s``, when its ``data``
is null, or when ``as_of`` is missing. Event titles and other values are data
only and are never logged.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import datetime, timedelta

import httpx

logger = logging.getLogger(__name__)

_TIMEOUT = 5.0

#: How often the file is read while a board is wanted.
POLL_INTERVAL = timedelta(seconds=30)

_DEFAULT_STALE_AFTER_S = 300

#: Numbers beyond this are garbage, not readings; they read as absent.
_NUM_LIMIT = 1e9

#: Board block types whose data lives under a different key in the file.
_DATA_KEY = {"temp": "indoor"}
#: Block types the file carries. ``time`` is the frame's clock and ``weather``
#: is fetched by the frame, so neither has an envelope here.
_FILE_BLOCKS = ("calendar", "temp", "garage", "litter", "printer", "claude")


@dataclass(frozen=True)
class BlockDoc:
    """One block's envelope."""

    as_of: datetime | None
    stale_after_s: int
    data: dict | None

    def is_stale(self, now: datetime) -> bool:
        if self.data is None or self.as_of is None:
            return True
        return (now - self.as_of).total_seconds() > self.stale_after_s


@dataclass(frozen=True)
class BoardData:
    blocks: dict[str, BlockDoc]
    generated_at: datetime | None = None


_EMPTY = BlockDoc(as_of=None, stale_after_s=_DEFAULT_STALE_AFTER_S, data=None)


def parse_board_data(doc: object) -> BoardData | None:
    """The document as ``BoardData``, or ``None`` when it is not one.

    A block that is not a well-formed envelope reads as an empty (stale) block;
    the others are unaffected.
    """
    if not isinstance(doc, dict):
        return None
    raw_blocks = doc.get("blocks")
    if not isinstance(raw_blocks, dict):
        return None
    blocks = {
        key: _block(raw) for key, raw in raw_blocks.items() if isinstance(key, str)
    }
    return BoardData(blocks=blocks, generated_at=_aware(doc.get("generated_at")))


def _block(raw: object) -> BlockDoc:
    if not isinstance(raw, dict):
        return _EMPTY
    stale_after = raw.get("stale_after_s")
    if (
        isinstance(stale_after, bool)
        or not isinstance(stale_after, int)
        or stale_after <= 0
    ):
        stale_after = _DEFAULT_STALE_AFTER_S
    data = raw.get("data")
    return BlockDoc(
        as_of=_aware(raw.get("as_of")),
        stale_after_s=stale_after,
        data=data if isinstance(data, dict) else None,
    )


def block_for(data: BoardData | None, block: str) -> BlockDoc | None:
    """The envelope for a board block type, or ``None`` for ``time`` and ``weather``.

    A block the file does not carry (or no file at all) is an empty envelope,
    which reads as stale.
    """
    if block not in _FILE_BLOCKS:
        return None
    if data is None:
        return _EMPTY
    return data.blocks.get(_DATA_KEY.get(block, block), _EMPTY)


def num(data: object, key: str) -> float | None:
    """``data[key]`` when it is a real number (not a bool), else ``None``."""
    if not isinstance(data, dict):
        return None
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        if not math.isfinite(value):
            return None
    except OverflowError:
        return None
    return value if abs(value) <= _NUM_LIMIT else None


def text(data: object, key: str) -> str | None:
    """``data[key]`` when it is a string, else ``None``."""
    if not isinstance(data, dict):
        return None
    value = data.get(key)
    return value if isinstance(value, str) else None


def flag(data: object, key: str) -> bool | None:
    """``data[key]`` when it is a bool, else ``None``."""
    if not isinstance(data, dict):
        return None
    value = data.get(key)
    return value if isinstance(value, bool) else None


def fetch_board_data(client: httpx.Client, host: str) -> BoardData | None:
    """GET ``http://{host}/board-data.json``; ``None`` on any failure."""
    try:
        response = client.get(f"http://{host}/board-data.json", timeout=_TIMEOUT)
    except httpx.HTTPError as error:
        logger.debug("board data fetch failed: %s", error)
        return None
    if response.status_code != 200:
        logger.debug("board data returned %s", response.status_code)
        return None
    try:
        return parse_board_data(response.json())
    except ValueError as error:
        logger.debug("board data was not JSON: %s", error)
        return None


class BoardDataPoller:
    """Reads the file on a 30 second cadence while wanted, keeping the last one."""

    def __init__(self, client: httpx.Client, host: str) -> None:
        self._client = client
        self._host = host
        self._last: BoardData | None = None
        self._attempted_at: datetime | None = None
        self.failing = False

    def poll(self, now: datetime, wanted: bool) -> BoardData | None:
        """The latest document. Fetches only when ``wanted`` and 30 s are due."""
        # A negative elapsed time (the clock stepped back) counts as due.
        if wanted and (
            self._attempted_at is None
            or not timedelta(0) <= now - self._attempted_at < POLL_INTERVAL
        ):
            self._attempted_at = now
            fresh = fetch_board_data(self._client, self._host)
            if fresh is not None:
                self._last = fresh
                if self.failing:
                    self.failing = False
                    logger.info("board data recovered")
            elif not self.failing:
                self.failing = True
                logger.warning("board data unavailable; keeping the last document")
        return self._last


def _aware(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None
