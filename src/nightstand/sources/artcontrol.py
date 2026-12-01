"""The hub's rotation control file.

The hub's ``snaphouse-artadmin`` service publishes ``art-control.json`` in its
public web root, served same-origin by nginx. It holds the rotation settings
(how often to rotate, which folders rotate) and the last command the room-picker
page issued (next, previous, or show a piece). The frame reads it each cycle:
the settings override the local config and the command drives the rotation state
machine.

``fetch_control`` GETs the file and reduces it to an ``ArtControl``. A missing,
unreachable, or malformed file (no response, bad JSON, or no usable ``settings``)
returns ``None`` so the caller falls back to its local config, exactly as a
missing now-playing file means nothing playing. The shape is pinned in the hub's
``docs/cross-repo-features.md`` (the "Art control file" contract).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime

import httpx

logger = logging.getLogger(__name__)

_TIMEOUT = 5.0

#: The rotation intervals the page offers, in minutes. A hub value outside this
#: set is ignored and the default is used, so a spoofed or buggy control file
#: cannot drive the panel to an unsupported cadence.
ALLOWED_INTERVALS = frozenset({15, 30, 60, 120, 180, 360, 720, 1440})
DEFAULT_INTERVAL = 60

_ACTIONS = ("next", "previous", "show", "show_board")


@dataclass(frozen=True)
class ArtControl:
    """The rotation settings and last command from the hub's control file.

    ``rotate_minutes``, ``folders_enabled``, and ``min_aspect`` are the settings;
    ``seq``, ``action``, and ``piece`` are the last command, all ``None`` when the
    hub has issued no command yet. ``seq`` only increases, so a frame acts on a
    command whose ``seq`` is greater than the last one it applied. ``min_aspect``
    is the rotation cutoff (the one source of truth for every frame) and is
    ``None`` when the hub does not set one, so the frame keeps its local config.
    """

    rotate_minutes: int
    folders_enabled: tuple[str, ...]
    seq: int | None
    action: str | None
    piece: str | None
    min_aspect: float | None = None
    #: ``show_board`` only: the board to show and when its hold ends.
    board: str | None = None
    hold_until: datetime | None = None


def fetch_control(
    client: httpx.Client, host: str, frame_id: str
) -> ArtControl | None:
    """Read ``http://{host}/art-control.json`` into an ``ArtControl``, or ``None``.

    ``host`` is the hub's HTTP authority (host, or host:port off the default port
    80). ``frame_id`` is this frame's inventory id: a command scoped to a
    different frame reads as no command, so it never moves this frame, while a
    command with no ``frame`` reaches every frame (the compatible default). The
    rotation settings follow this frame's own ``frames`` entry key by key, else the
    shared ``settings``; ``min_aspect`` is always shared. Returns ``None`` for
    anything the frame cannot use, which the caller treats as "no hub control,
    use the local config".
    """
    doc = _get(client, host)
    if not isinstance(doc, dict):
        return None
    settings = doc.get("settings")
    if not isinstance(settings, dict):
        return None

    entry = _frame_entry(doc.get("frames"), frame_id)
    rotate_minutes = _interval(entry.get("rotate_minutes")) or _shared_interval(
        settings.get("rotate_minutes")
    )
    own_folders = _folders(entry.get("folders_enabled"))
    folders_enabled = (
        own_folders
        if own_folders is not None
        else _folders(settings.get("folders_enabled")) or ()
    )

    raw_aspect = settings.get("min_aspect")
    min_aspect = raw_aspect if _is_aspect(raw_aspect) else None

    seq, action, piece, board, hold_until = _command(doc.get("command"), frame_id)
    return ArtControl(
        rotate_minutes=rotate_minutes,
        folders_enabled=folders_enabled,
        seq=seq,
        action=action,
        piece=piece,
        min_aspect=min_aspect,
        board=board,
        hold_until=hold_until,
    )


def _frame_entry(frames: object, frame_id: str) -> dict:
    """This frame's own ``frames`` entry, or an empty dict when there is none.

    A missing or malformed ``frames`` value (an old hub, a list, a string) and a
    malformed entry both read as no entry, so every key falls back to the shared
    settings. Another frame's entry is never consulted.
    """
    if not isinstance(frames, dict):
        return {}
    entry = frames.get(frame_id)
    return entry if isinstance(entry, dict) else {}


def _interval(value: object) -> int | None:
    """``value`` when it is an allowed rotation interval, else ``None``."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value in ALLOWED_INTERVALS else None


def _shared_interval(value: object) -> int:
    """The shared interval, or the default when it is not an allowed one."""
    return _interval(value) or DEFAULT_INTERVAL


def _folders(value: object) -> tuple[str, ...] | None:
    """The folder names in ``value`` (strings only), or ``None`` when not a list."""
    if not isinstance(value, list):
        return None
    return tuple(f for f in value if isinstance(f, str))


def _command(
    command: object, frame_id: str
) -> tuple[int | None, str | None, str | None, str | None, datetime | None]:
    """The command's ``(seq, action, piece, board, hold_until)``.

    Each is ``None`` when absent or bad. A ``show_board`` without a usable board
    and an aware ``hold_until`` reads as no action, but its ``seq`` still counts.

    A command scoped to a different frame reads as no command: its ``frame`` is
    present and is not this frame's id, so returning all ``None`` leaves the
    rotation state machine untouched, exactly as if the field were absent.
    """
    if not isinstance(command, dict):
        return None, None, None, None, None
    if not _command_applies(command.get("frame"), frame_id):
        return None, None, None, None, None
    raw_seq = command.get("seq")
    # bool is an int subclass but never a sequence number.
    seq = raw_seq if _is_seq(raw_seq) else None
    action = command.get("action")
    if action not in _ACTIONS:
        action = None
    raw_piece = command.get("piece")
    piece = raw_piece if isinstance(raw_piece, str) else None
    board = None
    hold_until = None
    if action == "show_board":
        raw_board = command.get("board")
        hold_until = _aware(command.get("hold_until"))
        if isinstance(raw_board, str) and raw_board and hold_until is not None:
            board = raw_board
        else:
            action, hold_until = None, None
    return seq, action, piece, board, hold_until


def _aware(value: object) -> datetime | None:
    """An aware ISO-8601 stamp, or ``None``."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _command_applies(frame: object, frame_id: str) -> bool:
    """Whether a command scoped to ``frame`` reaches this frame.

    An absent or ``null`` ``frame`` reaches every frame (the compatible default);
    otherwise only the frame whose id matches. A malformed, non-matching ``frame``
    (a number, say) is not this frame's id, so the command is left alone.
    """
    return frame is None or frame == frame_id


def _is_seq(value: object) -> bool:
    """Whether ``value`` is a usable command sequence number (an int, not a bool)."""
    return isinstance(value, int) and not isinstance(value, bool)


def _is_aspect(value: object) -> bool:
    """Whether ``value`` is a usable aspect cutoff: a positive number, not a bool."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0


def _get(client: httpx.Client, host: str) -> object | None:
    """The parsed control document, or ``None`` when it cannot be read."""
    try:
        response = client.get(f"http://{host}/art-control.json", timeout=_TIMEOUT)
    except httpx.HTTPError as error:
        logger.debug("art control fetch failed: %s", error)
        return None
    if response.status_code != 200:
        logger.debug("art control returned %s", response.status_code)
        return None
    try:
        return response.json()
    except ValueError as error:
        logger.debug("art control was not JSON: %s", error)
        return None
