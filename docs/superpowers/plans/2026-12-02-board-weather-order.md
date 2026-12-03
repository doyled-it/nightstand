# Show now weather order and the empty calendar look

Two defects from the Office frame hardware test of a Show now board.

## Show now weather

1. `_run_once` reads the art control (`sources.art`) and applies a new hold to
   `state.board_hold` before the forecast decision, so `_boards_need_weather`
   sees a fresh `show_board` in the same cycle.
2. `AppState.hold_seen` records when each hold seq was first seen. `_run_board`
   holds an unpushed hold whose board has a weather block with a stale weather
   value, until the forecast is present or 25 s (`HOLD_WEATHER_WAIT`) have
   passed. No sleep: it is a decision retried each 10 s cycle.
3. A stale to live weather transition on the held board is an urgent event
   (`shown.weather_event`), keyed per hold (`weather:<seq>`) and remembered in
   `board-drawn.json` `consumed`, so it bypasses the gap through the planner's
   existing `urgent` flag, once per hold. Scheduled and pinned boards never
   raise it.

## Empty calendar

A calendar doc whose data has `calendars == []` is live and empty: shown value
`("calendar-empty",)`, normal "Today" header, body "No calendars yet".

## Tests (TDD)

`tests/test_boards_weather_order.py` (loop, table driven, fake clock) and
`tests/test_boards_empty_calendar.py` (value, tile, goldens).
