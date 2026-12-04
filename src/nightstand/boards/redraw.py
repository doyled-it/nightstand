"""The redraw planner: when and how a board reaches the panel.

Pure apart from ``BoardDrawnStore``, which persists what was last drawn.

The rules, in order:

1. Nothing to draw (same board, same layout, every shown value unchanged, and the
   last full refresh under three hours old) gives ``("none",)``.
2. Quiet hours hold every redraw, urgent or not, unless the caller marks the
   cycle as a command or a pin change (it then passes ``quiet_hold=False``).
3. Nothing redraws within ``gap_minutes`` of the last push (tile or full, of any
   screen) unless an urgent event happened (the garage opening, a print failing)
   or the caller bypasses the gap (a show-now command).
4. A new board, a new window, hold or pin instance, a changed layout, a missing
   record, or a full refresh older than ``BOARD_FULL_REFRESH_S`` is a full
   redraw, once the gap allows.
5. A Claude tile whose only change is a percent that stays inside its color band
   (green under 70, yellow 70 to 89, red from 90) waits until
   ``CLAUDE_MIN_MINUTES`` have passed since the last push (the ordinary gap
   still applies on top). It rides along when
   another tile redraws. Any other Claude change (a band crossing, a new reset
   time, data appearing or going) is not held.
6. Otherwise changed slots wait for the gap and go out in one push: the bounding
   box of their tiles through ``display.plan_redraw``, which becomes a full
   redraw when it covers more than half the panel.

The region counters and the 4 hour backstop live in ``display.RegionPusher``;
the planner's 3 hour full refresh is the board's own, scheduled one.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from nightstand.boards.layouts import PANEL_SIZE, SLOTS
from nightstand.boards.shown import MARKER_SLOT, ShownValue
from nightstand.display import plan_redraw

logger = logging.getLogger(__name__)

#: A full redraw at least this often while a board is up.
BOARD_FULL_REFRESH_S = 3 * 3600

#: A Claude tile that only moved a percent inside its color band redraws at most
#: this often (the shown value is the exact percent, so without this a busy
#: session would push the panel on every percent).
CLAUDE_MIN_MINUTES = 15

DRAWN_FILE = "board-drawn.json"

#: A stamp this far ahead of ``now`` means the clock stepped back (or the record
#: is bad): the push is allowed, planned full, and the stamps reset.
CLOCK_SLACK = timedelta(minutes=1)

#: How many consumed urgent events a record remembers.
CONSUMED_KEEP = 8

#: The corner the health marker is drawn in (``screens/marker.py``).
MARKER_BOX = (778, 8, 792, 22)


@dataclass(frozen=True)
class BoardDrawn:
    """What the panel shows of the board: its key, layout and shown values.

    ``values`` maps a slot index to its shown value. ``last_push`` and
    ``last_full`` are when the board last reached the panel, and when it last did
    so as a full redraw.
    """

    key: tuple
    layout: str
    values: dict[int, ShownValue]
    last_push: datetime | None
    last_full: datetime | None
    #: Ids of urgent events already acted on, so a restart or a stale flip
    #: cannot fire one again.
    consumed: tuple[str, ...] = ()


def plan_board_redraw(
    *,
    key: tuple,
    layout: str,
    values: dict[int, ShownValue],
    drawn: BoardDrawn | None,
    now: datetime,
    gap_minutes: int,
    last_push: datetime | None = None,
    urgent: bool = False,
    bypass_gap: bool = False,
    quiet_hold: bool = False,
) -> tuple:
    """``("none",)``, ``("region", box)`` or ``("full",)`` for this cycle."""
    future = [
        t
        for t in (
            last_push,
            drawn.last_push if drawn else None,
            drawn.last_full if drawn else None,
        )
        if t is not None and t - now > CLOCK_SLACK
    ]
    full = (
        bool(future)
        or drawn is None
        or drawn.key != key
        or drawn.layout != layout
        or set(drawn.values) != set(values)
        or drawn.last_full is None
        or (now - drawn.last_full).total_seconds() >= BOARD_FULL_REFRESH_S
    )
    changed = (
        []
        if drawn is None
        else [i for i, v in values.items() if drawn.values.get(i) != v]
    )
    if not full and not changed:
        return ("none",)
    stamps = [t for t in (last_push, drawn.last_push if drawn else None) if t]
    since = (now - max(stamps)) if stamps else None
    held = [
        i
        for i in changed
        if _minor_claude(drawn.values.get(i) if drawn else None, values[i])
    ]
    if (
        not full
        and not urgent
        and not bypass_gap
        and held
        and len(held) == len(changed)
        and since is not None
        and since < timedelta(minutes=CLAUDE_MIN_MINUTES)
    ):
        return ("none",)
    if quiet_hold:
        return ("none",)
    if (
        not (urgent or bypass_gap or future)
        and last_push is not None
        and now - last_push < timedelta(minutes=gap_minutes)
    ):
        return ("none",)
    if full:
        return ("full",)
    slots = SLOTS[layout]
    boxes = [MARKER_BOX if i == MARKER_SLOT else slots[i].box for i in changed]
    return plan_redraw(boxes, PANEL_SIZE)


def _band(percent: object) -> int:
    return 2 if percent >= 90 else (1 if percent >= 70 else 0)


def _minor_claude(old: object, new: object) -> bool:
    """True when two ``claude`` shown values differ only by percents that stay in
    one color band (and both have data)."""
    try:
        if old[0] != "claude" or new[0] != "claude" or len(old) != len(new):
            return False
        for a, b in zip(old[1:], new[1:], strict=True):
            if a is None and b is None:
                continue  # a gauge with no data both times has not changed
            if a is None or b is None or a[1] != b[1]:
                return False
            if not (isinstance(a[0], int) and isinstance(b[0], int)):
                return False
            if _band(a[0]) != _band(b[0]):
                return False
        return old != new
    except (TypeError, IndexError, KeyError):
        return False


def after_push(
    drawn: BoardDrawn | None,
    key: tuple,
    layout: str,
    values: dict[int, ShownValue],
    now: datetime,
    outcome: str,
    fired: Sequence[str] = (),
) -> BoardDrawn:
    """The record after a push that ``RegionPusher`` reported as ``outcome``.

    ``fired`` are the urgent events this push acted on; they are remembered.
    """
    if (
        outcome == "full"
        or drawn is None
        or drawn.last_full is None
        or drawn.last_full - now > CLOCK_SLACK
    ):
        last_full = now
    else:
        last_full = drawn.last_full
    consumed = ((drawn.consumed if drawn else ()) + tuple(fired))[-CONSUMED_KEEP:]
    return BoardDrawn(
        key=key,
        layout=layout,
        values=dict(values),
        last_push=now,
        last_full=last_full,
        consumed=consumed,
    )


class BoardDrawnStore:
    """``board-drawn.json`` in the state directory. Atomic; bad means full next."""

    def __init__(self, path: Path) -> None:
        self._path = Path(path)

    def load(self) -> BoardDrawn | None:
        try:
            doc = json.loads(self._path.read_text())
            return BoardDrawn(
                key=_tuplify(doc["key"]),
                layout=_layout(doc["layout"]),
                values={
                    int(index): _tuplify(value)
                    for index, value in doc["values"].items()
                },
                last_push=_stamp(doc["last_push"]),
                last_full=_stamp(doc["last_full"]),
                consumed=_consumed(doc.get("consumed")),
            )
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None

    def save(self, record: BoardDrawn) -> bool:
        """Write the record; ``False`` (never an exception) when it cannot."""
        document = {
            "key": record.key,
            "layout": record.layout,
            "values": {str(i): v for i, v in record.values.items()},
            "last_push": record.last_push.isoformat() if record.last_push else None,
            "last_full": record.last_full.isoformat() if record.last_full else None,
            "consumed": list(record.consumed),
        }
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(
                dir=self._path.parent, prefix=".board-drawn-", suffix=".tmp"
            )
            try:
                with os.fdopen(fd, "w") as handle:
                    json.dump(document, handle)
                os.replace(tmp, self._path)
            except OSError:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        except OSError as error:
            logger.warning("board drawn record write failed: %s", error)
            return False
        return True

    def clear(self) -> None:
        """Forget the record: the panel no longer shows the board."""
        try:
            self._path.unlink()
        except FileNotFoundError:
            pass
        except OSError as error:
            logger.debug("board record could not be removed: %s", error)


def _consumed(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError("bad consumed list")
    return tuple(value)


def _layout(value: object) -> str:
    if not isinstance(value, str) or value not in SLOTS:
        raise ValueError("unknown layout")
    return value


def _stamp(value: object) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("bad stamp")
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("naive stamp")
    return parsed


def _tuplify(value: object) -> object:
    """JSON lists back into the tuples the reducers produce."""
    if isinstance(value, list):
        return tuple(_tuplify(item) for item in value)
    return value
