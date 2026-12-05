"""Shown values: what a block displays, reduced so it changes only when it matters.

Each reducer maps a block's data (and its staleness) to a small hashable value.
The redraw planner compares the value drawn with the new one, so a block redraws
only when this value differs. The reducers are pure.

A stale block keeps its last value: ``("stale", as_of minute, live value)``, the
live value being the one the block would show from its last data at the time of
that data (a frozen snapshot; a kept printer reads online). With no data
there is nothing to keep and the value is ``("stale", None)``. A source going
stale, or coming back, is a change, and a stale block changes again only when
the kept value or the minute does.

Event titles are private. The calendar reducer hashes them (SHA-256, truncated)
into its key, and nothing here logs a value.

| block    | the value changes when                                              |
|----------|---------------------------------------------------------------------|
| calendar | the visible events change (start, title hash, calendar), a calendar's |
|          | colour or stale flag changes, an event comes within 10 minutes of     |
|          | starting ("soon"), or starts ("now"): two flips per event            |
| garage   | the door state, link, obstruction or lockout changes                 |
| litter   | the state word, drawer or litter level in 10% steps, drawer full, or |
|          | online changes                                                       |
| printer  | state, percent in 10% steps, minutes left in 15 minute steps, the    |
|          | age bucket of a finished or failed print, online, or the urgent flag |
| claude   | a gauge (five_hour, weekly) moves a whole percent or its reset       |
|          | changes by a minute (the planner paces the redraws)                  |
| temp     | the indoor temperature (whole degrees), target or mode changes       |
| weather  | the forecast's current temperature, description, high or low changes, |
|          | or the sky passes sunset or sunrise (night flag)                      |
| time     | the render time passes a quarter hour                                |
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Hashable
from datetime import UTC, datetime, timedelta, tzinfo
from typing import NamedTuple

from nightstand.sources.boarddata import BlockDoc, flag, num, text
from nightstand.sources.weather import Forecast

#: How far ahead an event counts as "soon" (flips the calendar marker).
SOON = timedelta(minutes=10)
#: The forecast goes stale after this long without a good fetch.
WEATHER_STALE_AFTER = timedelta(hours=2)
TIME_STEP_MINUTES = 15

GARAGE_STATES = ("open", "closed", "opening", "closing")

ShownValue = Hashable

#: The health marker is a pseudo slot, so a marker change is a planned redraw of
#: its corner like any other change, never a silent divergence of the mirror.
MARKER_SLOT = -1


def calendar_event_count(rect_size: tuple[int, int]) -> int:
    """How many events the slot lists: 3 in a wide slot, 6 in any large one."""
    width, height = rect_size
    if width >= 700 and height < 250:
        return 3
    return 6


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
    """The shown value of one block at ``now``.

    Total: a reducer that raises on odd data reads as a stale block.
    """
    try:
        return _shown_value(
            block, options, doc, now, tz, rect_size, forecast, forecast_at
        )
    except Exception:  # never let a bad value stop the board; never log it
        return stale_value(None)


def _shown_value(block, options, doc, now, tz, rect_size, forecast, forecast_at):
    if block == "time":
        floored = floor_time(now, tz)
        return ("time", floored.date().isoformat(), floored.hour, floored.minute)
    if block == "weather":
        return _weather(now, forecast, forecast_at)
    if block == "calendar" and _no_calendars(doc):
        # The hub publishes an empty calendar block with ``as_of`` null until the
        # first calendar is added. That is live and empty, not stale.
        return CALENDAR_EMPTY
    if doc is None or doc.data is None:
        return stale_value(None)
    reducer = _REDUCERS.get(block)
    if reducer is None:
        return ("unknown", block)
    if not doc.is_stale(now):
        return _reduce(block, reducer, doc.data, options, now, rect_size, tz)
    # A stale tile is a frozen snapshot: reduced at the last good time, so the
    # clock never moves it (printer age, calendar ended events, Now, Soon, Tmrw).
    at = doc.as_of if doc.as_of is not None else now
    kept = _reduce(block, reducer, doc.data, options, at, rect_size, tz)
    if block == "printer" and kept[5] is False:
        # An offline printer keeps its last state and percent under the strip.
        kept = kept[:5] + (True,) + kept[6:]
    return stale_value(doc.as_of, kept)


def _reduce(block, reducer, data, options, now, rect_size, tz) -> ShownValue:
    if block == "calendar":
        return _calendar(data, options, now, rect_size, tz)
    return reducer(data, options, now, rect_size)


#: The shown value of a calendar block with no calendars linked yet.
CALENDAR_EMPTY: ShownValue = ("calendar-empty",)


def _no_calendars(doc: BlockDoc | None) -> bool:
    data = doc.data if doc is not None else None
    calendars = data.get("calendars") if isinstance(data, dict) else None
    return isinstance(calendars, list) and not calendars


def stale_value(
    as_of: datetime | None, kept: ShownValue | None = None
) -> ShownValue:
    """``("stale", minute of the last good data, kept value)``, or ``("stale", None)``.

    ``kept`` is the live value of the last good data. A block with no data has
    no last good minute and nothing to keep: its envelope's ``as_of`` may move
    every minute (keepalives) and must not redraw the tile.
    """
    if kept is None:
        return ("stale", _minute(as_of) if as_of is not None else None)
    return ("stale", _minute(as_of), kept)


def _minute(stamp: datetime | None) -> str | None:
    if stamp is None:
        return None
    try:
        return stamp.astimezone(UTC).strftime("%Y-%m-%dT%H:%MZ")
    except (OverflowError, ValueError):
        return None


def _weather(
    now: datetime, forecast: Forecast | None, forecast_at: datetime | None
) -> ShownValue:
    if forecast is None or forecast_at is None:
        return stale_value(None)
    stale = now - forecast_at > WEATHER_STALE_AFTER
    # A stale tile keeps the sky it had at the last good fetch.
    night = _is_night(forecast, forecast_at if stale else now)
    live = (
        "weather",
        forecast.now_temp,
        forecast.description,
        forecast.high,
        forecast.low,
        night,
    )
    if stale:
        return stale_value(forecast_at, live)
    return live


def _is_night(forecast: Forecast, when: datetime) -> bool:
    """True from today's sunset until sunrise. Without both times it reads day."""
    rise, sunset = forecast.sunrise, forecast.sunset
    if rise is None or sunset is None:
        return False
    try:
        return when < rise or when >= sunset
    except TypeError:  # a naive time against an aware one
        return False


# --- calendar -----------------------------------------------------------------


class Event(NamedTuple):
    """One calendar event, as the tile lists it. ``title`` is private."""

    start: datetime
    end: datetime
    title: str
    calendar: str
    all_day: bool


class CalendarItems(NamedTuple):
    """What a calendar tile draws: the timed events it lists, and the all-day set."""

    visible: tuple[Event, ...]
    all_day: tuple[Event, ...]


def calendar_items(
    data: dict, options: dict, now: datetime, rect_size: tuple[int, int]
) -> CalendarItems:
    """The events the calendar block lists, shared by the reducer and the renderer.

    Events that have ended or whose calendar the board does not name are left
    out; the timed ones are sorted by start then title hash and cut to what the
    slot lists. Sharing this keeps the drawn tile and its shown value in step.
    """
    wanted = options.get("calendars")
    wanted = (
        {c for c in wanted if isinstance(c, str)} if isinstance(wanted, list) else None
    )
    timed: list[Event] = []
    all_day: list[Event] = []
    raw_events = data.get("events")
    for raw in raw_events if isinstance(raw_events, list) else []:
        event = _event(raw)
        if event is None:
            continue
        if event.end <= now or (wanted is not None and event.calendar not in wanted):
            continue
        (all_day if event.all_day else timed).append(event)
    timed.sort(key=lambda e: (e.start, _hash(e.title)))
    all_day.sort(key=lambda e: (e.start, _hash(e.title), e.calendar))
    return CalendarItems(
        tuple(timed[: calendar_event_count(rect_size)]), tuple(all_day)
    )


def is_later_day(start: datetime, now: datetime, tz: tzinfo | None) -> bool:
    """Whether ``start`` falls on a later local day than ``now`` in the frame's zone.

    It flips once at local midnight, and tells "8:15 tomorrow" from "8:15 tonight".
    """
    if tz is not None:
        start, now = start.astimezone(tz), now.astimezone(tz)
    else:
        start = start.astimezone(now.tzinfo) if now.tzinfo else start
    return start.date() > now.date()


def event_id(event: Event) -> tuple:
    """The part of an event's key that does not depend on the clock."""
    return (_minute(event.start), _hash(event.title), event.calendar)


def _event_key(event: Event, now: datetime, tz: tzinfo | None) -> tuple:
    return event_id(event) + (is_later_day(event.start, now, tz),)


def _calendar(
    data: dict, options: dict, now: datetime, rect_size, tz: tzinfo | None = None
) -> ShownValue:
    items = calendar_items(data, options, now, rect_size)
    marked = tuple(
        _event_key(e, now, tz) + (_marker(e.start, now),) for e in items.visible
    )
    return (
        "calendar",
        marked,
        tuple(sorted(_event_key(e, now, tz) for e in items.all_day)),
        _calendars(data),
    )


def _calendars(data: dict) -> tuple:
    """Each linked calendar's colour and stale flag, which the tile draws."""
    raw = data.get("calendars")
    out = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            continue
        color = item.get("color")
        stale = item.get("stale")
        out.append(
            (
                item["id"],
                color if isinstance(color, str) else None,
                stale if isinstance(stale, bool) else None,
            )
        )
    # Ordered by id, so a duplicated id keeps its first entry in sorted order.
    order = sorted(out, key=lambda entry: (entry[0], repr(entry[1:])))
    first: dict[str, tuple] = {}
    for entry in order:
        first.setdefault(entry[0], entry)
    return tuple(first.values())


def _event(raw: object) -> Event | None:
    if not isinstance(raw, dict):
        return None
    start, end = _stamp(raw.get("start")), _stamp(raw.get("end"))
    title, calendar = raw.get("title"), raw.get("calendar")
    if start is None or end is None:
        return None
    if not isinstance(title, str) or not isinstance(calendar, str):
        return None
    return Event(start, end, title, calendar, raw.get("all_day") is True)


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


def _step(value: float | None, size: int) -> int | None:
    return None if value is None else int(value) // size * size


def _garage(data: dict, options, now, rect_size) -> ShownValue:
    state = text(data, "state")
    return (
        "garage",
        state if state in GARAGE_STATES else "unknown",
        flag(data, "obstruction"),
        flag(data, "lockout"),
        flag(data, "link_up"),
    )


def _litter(data: dict, options, now, rect_size) -> ShownValue:
    word = text(data, "state_text") or text(data, "state")
    return (
        "litter",
        word,
        _step(num(data, "drawer_percent"), 10),
        _step(num(data, "litter_percent"), 10),
        flag(data, "drawer_full"),
        flag(data, "online"),
    )


def age_bucket(then: datetime | None, now: datetime) -> str | None:
    """How long ago ``then`` was, coarsely: 15 minute buckets up to 2 hours, then
    whole hours up to 2 days, then days. Moves when the tile's text would."""
    if then is None:
        return None
    minutes = max(0, int((now - then).total_seconds() // 60))
    if minutes < 120:
        return f"m{minutes // 15 * 15}"
    if minutes < 48 * 60:
        return f"h{minutes // 60}"
    return f"d{minutes // 1440}"


def _job_hash(data: dict, rect_size) -> str | None:
    """A digest of the job name for a large slot (which draws it), else None.

    The name is personal data: only its hash is kept, so a rename redraws a large
    tile and a small slot never changes.
    """
    if rect_size[1] < 250:
        return None
    name = data.get("name")
    name = name.strip()[:60] if isinstance(name, str) else ""
    return _hash(name) if name else None


def _printer(data: dict, options, now, rect_size) -> ShownValue:
    state = text(data, "state")
    ended = None
    if state in ("finished", "failed"):
        ended = _stamp(data.get(f"{state}_at"))
    return (
        "printer",
        state,
        _step(num(data, "percent"), 10),
        _step(num(data, "minutes_left"), 15),
        age_bucket(ended, now),
        flag(data, "online"),
        _job_hash(data, rect_size),
        data.get("urgent") == "print_failed",
    )


#: The pinned Claude block schema: two gauges, by id.
CLAUDE_GAUGES = ("five_hour", "weekly")


def _claude(data: dict, options, now, rect_size) -> ShownValue:
    limits = data.get("limits")
    found: dict[str, tuple] = {}
    for limit in limits if isinstance(limits, list) else []:
        if not isinstance(limit, dict):
            continue
        gauge = limit.get("id")
        if gauge not in CLAUDE_GAUGES or gauge in found:
            continue
        percent = num(limit, "percent")
        if percent is None or not 0 <= percent <= 100:
            continue  # a bad percent reads as "no data" for that gauge
        found[gauge] = (int(round(percent)), _minute(_stamp(limit.get("resets_at"))))
    return ("claude",) + tuple(found.get(g) for g in CLAUDE_GAUGES)


def _temp(data: dict, options, now, rect_size) -> ShownValue:
    degrees, target = num(data, "temp_f"), num(data, "target_f")
    return (
        "temp",
        None if degrees is None else math.floor(degrees + 0.5),
        None if target is None else math.floor(target + 0.5),
        text(data, "mode"),
    )


_REDUCERS = {
    "calendar": _calendar,
    "garage": _garage,
    "litter": _litter,
    "printer": _printer,
    "claude": _claude,
    "temp": _temp,
}


def weather_event(previous: object, new: object) -> bool:
    """A weather value going from stale to live: the forecast arrived.

    Only a held board treats this as urgent (``app._run_board``); the id it is
    keyed by there carries the hold's seq, so it fires once per hold.
    """
    return (
        isinstance(previous, tuple)
        and isinstance(new, tuple)
        and previous[:1] == ("stale",)
        and new[:1] == ("weather",)
    )


# --- urgent events ------------------------------------------------------------


def urgent_event(
    block: str,
    previous: ShownValue | None,
    new: ShownValue,
    data: dict | None,
    as_of: datetime | None = None,
) -> str | None:
    """The id of an urgent event, else ``None``. The new value must be fresh.

    Two events may break the gap. The printer: the hub's ``urgent`` field going
    to ``"print_failed"`` (a cancelled print has ``urgent`` null and is never
    urgent). The garage: fresh closed or closing to fresh opening or open.
    Nothing drawn before is never an event (the first draw is a full one anyway).

    The id (``failed_at`` for a print, ``since`` for the door) is remembered by the
    caller, so an event fires once: a flapping source or a restart finds it
    consumed. A print that fails while the drawn tile is stale is an event too, but
    only when ``failed_at`` can key it; without it the id falls back to the
    ``as_of`` minute and then only against a fresh, not yet urgent tile, since a
    moving ``as_of`` could not otherwise be told from a new failure.
    """
    if (
        previous is None
        or not isinstance(previous, tuple)
        or not isinstance(new, tuple)
        or new[0] == "stale"
        or data is None
    ):
        return None
    was_stale = previous[0] == "stale"
    if was_stale and _kept_printer_urgent(previous):
        return None  # a failure already drawn under a stale tile is not an event
    if block == "printer" and new[0] == "printer" and new[-1] is True:
        if not was_stale and (previous[0] != "printer" or previous[-1] is True):
            return None
        failed_at = text(data, "failed_at")
        if failed_at:
            return f"printer:{failed_at}"
        if not was_stale and _minute(as_of):
            return f"printer:{_minute(as_of)}"
        return None
    if block == "garage" and new[0] == "garage" and not was_stale:
        if (
            previous[0] == "garage"
            and new[1] in ("opening", "open")
            and previous[1] in ("closed", "closing")
        ):
            return f"garage:{text(data, 'since') or new[1]}"
    return None


def _kept_printer_urgent(previous: tuple) -> bool:
    kept = previous[2] if len(previous) == 3 else None
    return (
        isinstance(kept, tuple)
        and kept[:1] == ("printer",)
        and len(kept) > 1
        and kept[-1] is True
    )
