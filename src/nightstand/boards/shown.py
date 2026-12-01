"""Shown values: what a block displays, reduced so it changes only when it matters.

Each reducer maps a block's data (and its staleness) to a small hashable value.
The redraw planner compares the value drawn with the new one, so a block redraws
only when this value differs. The reducers are pure.

A stale block's value is ``("stale", as_of minute)``: a source going stale, or
coming back, is a change, and a block that stays stale does not change again.

Event titles are private. The calendar reducer hashes them (SHA-256, truncated)
into its key, and nothing here logs a value.

| block    | the value changes when                                              |
|----------|---------------------------------------------------------------------|
| calendar | the visible events change (start, title hash, calendar), or an event |
|          | is within 10 minutes of starting, or is on                           |
| garage   | the door state changes (open, closed, opening, closing)              |
| litter   | the state word, the drawer in 10% steps, or online changes           |
| printer  | state, percent in 10% steps, minutes left in 15 minute steps         |
| claude   | a limit moves a 5% step, or its reset time changes by a minute       |
| temp     | the indoor temperature changes by a whole degree                     |
| weather  | the half hour bucket turns                                           |
| time     | the render time passes a quarter hour                                |
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Hashable
from datetime import UTC, datetime, timedelta, tzinfo

from nightstand.sources.boarddata import BlockDoc, num, text
from nightstand.sources.weather import Forecast

#: How far ahead an event counts as "soon" (flips the calendar marker).
SOON = timedelta(minutes=10)
#: The forecast goes stale after this long without a good fetch.
WEATHER_STALE_AFTER = timedelta(hours=2)
TIME_STEP_MINUTES = 15

GARAGE_STATES = ("open", "closed", "opening", "closing")

ShownValue = Hashable


def calendar_event_count(rect_size: tuple[int, int]) -> int:
    """How many events the slot lists: 3 in a wide slot, 6 or 5 in a large one."""
    width, height = rect_size
    if width >= 700 and height < 250:
        return 3
    return 6 if width >= 700 else 5


def floor_time(now: datetime, tz: tzinfo | None = None) -> datetime:
    """``now`` in ``tz`` floored to the quarter hour: the time the block shows."""
    local = now.astimezone(tz) if tz is not None else now
    return local.replace(
        minute=local.minute // TIME_STEP_MINUTES * TIME_STEP_MINUTES,
        second=0,
        microsecond=0,
    )


def display_minute(now: datetime, tz: tzinfo | None = None) -> tuple[int, int]:
    floored = floor_time(now, tz)
    return (floored.hour, floored.minute)


def shown_value(
    block: str,
    options: dict,
    doc: BlockDoc | None,
    now: datetime,
    *,
    tz: tzinfo | None,
    rect_size: tuple[int, int],
    forecast: Forecast | None = None,
    forecast_at: datetime | None = None,
) -> ShownValue:
    """The shown value of one block at ``now``."""
    if block == "time":
        floored = floor_time(now, tz)
        return ("time", floored.date().isoformat(), floored.hour, floored.minute)
    if block == "weather":
        return _weather(now, tz, forecast, forecast_at)
    if doc is None or doc.is_stale(now):
        return stale_value(doc.as_of if doc is not None else None)
    reducer = _REDUCERS.get(block)
    if reducer is None:
        return ("unknown", block)
    return reducer(doc.data, options, now, rect_size)


def stale_value(as_of: datetime | None) -> ShownValue:
    return ("stale", _minute(as_of))


def _minute(stamp: datetime | None) -> str | None:
    if stamp is None:
        return None
    return stamp.astimezone(UTC).strftime("%Y-%m-%dT%H:%MZ")


def _weather(
    now: datetime,
    tz: tzinfo | None,
    forecast: Forecast | None,
    forecast_at: datetime | None,
) -> ShownValue:
    if forecast is None or forecast_at is None:
        return stale_value(forecast_at)
    if now - forecast_at > WEATHER_STALE_AFTER:
        return stale_value(forecast_at)
    local = now.astimezone(tz) if tz is not None else now
    return ("weather", local.date().isoformat(), local.hour, local.minute // 30)


# --- calendar -----------------------------------------------------------------


def _calendar(data: dict, options: dict, now: datetime, rect_size) -> ShownValue:
    wanted = options.get("calendars")
    wanted = set(wanted) if isinstance(wanted, list) else None
    timed, all_day = [], []
    raw_events = data.get("events")
    for raw in raw_events if isinstance(raw_events, list) else []:
        parsed = _event(raw)
        if parsed is None:
            continue
        start, end, title, calendar, is_all_day = parsed
        if end <= now or (wanted is not None and calendar not in wanted):
            continue
        key = (_minute(start), _hash(title), calendar)
        (all_day if is_all_day else timed).append((start, key))
    timed.sort(key=lambda item: (item[0], item[1][1]))
    visible = timed[: calendar_event_count(rect_size)]
    marked = tuple(key + (_marker(start, now),) for start, key in visible)
    return ("calendar", marked, tuple(sorted(key for _, key in all_day)))


def _event(raw: object):
    if not isinstance(raw, dict):
        return None
    start, end = _stamp(raw.get("start")), _stamp(raw.get("end"))
    title, calendar = raw.get("title"), raw.get("calendar")
    if start is None or end is None:
        return None
    if not isinstance(title, str) or not isinstance(calendar, str):
        return None
    return start, end, title, calendar, raw.get("all_day") is True


def _marker(start: datetime, now: datetime) -> str | None:
    if start <= now:
        return "now"
    return "soon" if start - now <= SOON else None


def _hash(title: str) -> str:
    """A short digest of a private title, for the reducer key only."""
    return hashlib.sha256(title.encode("utf-8")).hexdigest()[:8]


def _stamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


# --- the other blocks ---------------------------------------------------------


def _garage(data: dict, options, now, rect_size) -> ShownValue:
    state = text(data, "state")
    return ("garage", state if state in GARAGE_STATES else "unknown")


def _litter(data: dict, options, now, rect_size) -> ShownValue:
    word = text(data, "state_text") or text(data, "state")
    drawer = num(data, "drawer_percent")
    online = data.get("online")
    return (
        "litter",
        word,
        None if drawer is None else int(drawer) // 10 * 10,
        online if isinstance(online, bool) else None,
    )


def _printer(data: dict, options, now, rect_size) -> ShownValue:
    state = text(data, "state")
    percent = num(data, "percent")
    left = num(data, "minutes_left")
    return (
        "printer",
        state,
        None if percent is None else int(percent) // 10 * 10,
        None if left is None else int(left) // 15 * 15,
        state == "failed",
    )


def _claude(data: dict, options, now, rect_size) -> ShownValue:
    limits = data.get("limits")
    steps = []
    for limit in limits if isinstance(limits, list) else []:
        percent = num(limit, "percent")
        reset = _stamp(limit.get("resets_at")) if isinstance(limit, dict) else None
        steps.append(
            (
                text(limit, "label"),
                None if percent is None else int(percent) // 5 * 5,
                _minute(reset),
            )
        )
    return ("claude", tuple(steps))


def _temp(data: dict, options, now, rect_size) -> ShownValue:
    degrees = num(data, "temp_f")
    return ("temp", None if degrees is None else math.floor(degrees + 0.5))


_REDUCERS = {
    "calendar": _calendar,
    "garage": _garage,
    "litter": _litter,
    "printer": _printer,
    "claude": _claude,
    "temp": _temp,
}


# --- urgent events ------------------------------------------------------------


def is_urgent(block: str, previous: ShownValue | None, new: ShownValue) -> bool:
    """Whether the change from ``previous`` to ``new`` may break the gap.

    Two events are urgent: the garage door starting to open, and a print
    failing. Nothing drawn before (``previous`` is ``None``) is never urgent, and
    a stale value is never an urgent event itself.
    """
    if previous is None or not isinstance(new, tuple) or new[0] == "stale":
        return False
    if block == "garage":
        if new[1] not in ("opening", "open"):
            return False
        if previous[0] == "stale":
            return new[1] == "opening"
        return previous[1] in ("closed", "closing")
    if block == "printer":
        failed = new[-1] is True
        was_failed = previous[0] == "printer" and previous[-1] is True
        return failed and not was_failed
    return False
