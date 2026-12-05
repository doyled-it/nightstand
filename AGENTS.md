# AGENTS.md

Guidance for coding agents working in `nightstand`. Read this before making
changes.

## What this is

Software for a bedside e-ink picture frame (Pimoroni Inky Impression 7.3 inch,
Spectra 6) driven by a Raspberry Pi. It shows art, now-playing audio, live
Padres games, and the morning weather. The full design is in
`docs/superpowers/specs/2026-11-06-nightstand-design.md`.

## Commands

The project uses [uv](https://docs.astral.sh/uv/). Python 3.11+.

- `uv sync` installs dependencies into `.venv`.
- `uv run pytest` runs the test suite.
- `uv run ruff check` lints. Add `--fix` to apply safe fixes.
- `uv run nightstand` runs the CLI entry point.
- `uv sync --extra pi` adds the Pi-only `inky` driver (installs only on the device).

CI runs `uv sync`, `uv run ruff check`, and `uv run pytest` on every push and
pull request. Keep all three green.

## Layout

```
src/nightstand/
  config.py     load_config() and the frozen Config dataclasses
  palette.py    the six-color palette (PURE, PANEL) and conversions
  crops.py      the hub's crop boxes: parse, the synced map, the drawn record
  text.py       font() loader and wrap() word wrapping
  cli.py        console entry point
  boards/       the board engine: spec, layouts, shown values, redraw planner
  screens/      one module per screen (art, now_playing, game, board, ...)
  sources/      one module per data source (hubnowplaying, mlb, weather, boarddata, ...)
  fonts/        bundled Inter TTFs and their license (OFL.txt)
scripts/        developer tools (record_mlb_fixtures.py records game fixtures)
tests/          pytest tests, one module per source module
config.example.toml   every config key with its default and placeholders
```

Recorded fixtures are real upstream responses. The MLB game fixtures under
`tests/fixtures/mlb/` are trimmed to the keys the parser reads (see
`scripts/record_mlb_fixtures.py`), since the full feed is hundreds of KB.

Local config overlays the defaults. The app reads an explicit path, then
`$NIGHTSTAND_CONFIG`, then `/etc/nightstand/local.toml`. Real coordinates and
anything identifying live in the untracked local config, never in the repo.

## Published files

The app and the self-updater publish into `paths.public`
(`/var/lib/nightstand/public`), which snaphouse's nginx on the nightstand host
serves over the LAN. Never commit these; they are written on the device.

- `status.json`: this machine's health, written only by the root self-updater
  (`deploy/update.sh`). See the health marker and the cross-repo status schema.
- `art-history.json`: the last 50 art pieces shown, newest first, rewritten
  atomically (0644) by the app each time the art screen is pushed to the panel.
  Shape `{"current": Piece | null, "history": [Piece, ...]}`, `current` the same
  object as `history[0]`, each `Piece` being
  `{"file", "id", "title", "artist", "source_url", "shown_at"}`. `id` is the
  piece id relative to the art folder (additive to the pinned contract; older
  entries have no `id` and the page falls back to `file`). snaphouse consumes
  it at `http://nightstand.local/nightstand/art-history.json`; the contract is
  pinned in the hub's `docs/cross-repo-features.md`.
- `frame.png` and `frame.json`: the frame mirror, rewritten atomically (0644) by
  the app after every successful push. `frame.png` is the image just sent to the
  panel passed through `palette.simulate_panel` (an 800x480 PNG that reads like
  the reflective panel); `frame.json` is `{"updated_at": iso, "screen": name}`.
  A write failure never stops the loop; it is logged once per outage, like the
  art history. The hub republishes both same-origin for the room-picker page's
  live frame mirror; a missing file hides the mirror.
- `frame.json` also carries two optional fields for the page's change feedback
  (contract in the hub's `docs/cross-repo-features.md`). `pending`
  (`{"seq", "id", "since", "state", "reason"}`) is written on the cycle a next,
  previous or show command moves the piece, before the e-ink push (`changing`),
  or when the piece is next but the frame draws another screen (`waiting`, reason
  `music`, `game`, `pin`, `settling` or `screen`, the generic one for any other scheduled
  screen such as the morning weather), or when the push raised (`failed`). Any
  later mirror write drops it, and a newer command replaces it. `applied_seq` is
  the seq of the latest command whose piece is on the panel, written on every
  mirror write after it and absent until the first. Confirmation is by seq only,
  never by comparing clocks. `ArtView.seq` (from `Rotation.last_applied_seq`) is
  set only for a command that ran for this frame and moved the piece, so another
  frame's command, a replay and the startup baseline write nothing.

Shared folders: Ente albums reach the frame through the same art index as any
other folder. `artsync` mirrors an enabled `ente-<albumId>` folder to the same
relative path with a sidecar whose line 1 is the album title, removes the files
and the directory when the folder is switched off or a piece disappears, and
ignores index keys it does not know (a piece `source`, the top-level
`ente_sync`). The sync code needed no Ente-specific branch.

Art sidecar captions (`<image file>.txt`, one beside each image): line 1 title,
line 2 artist (may be empty), optional line 3 the museum object page as an
`https` URL (ignored unless it parses as https). Without a sidecar the title
falls back to the filename.

Art rotation: pieces live in `art.dir` as `folder/file` (top-level files are the
built-in "Collection"; one subfolder level is a user folder, deeper nesting and
hidden folders are ignored), each with an `id` that is its path relative to
`art.dir`. `ArtLibrary.eligible` lists the pieces that may rotate; `Rotation`
(`rotation.py`) keeps the frame's place (current id, when it was shown, the last
command's `seq`, and a 20-deep back stack) in `paths.state/rotation.json`, so a
restart resumes rather than jumping. It advances when the hub's interval (this
frame's own `rotate_minutes`, else the shared one) has passed since the last change, follows next/previous/show commands from
`art-control.json`, and never replays a command it already applied or one seen
for the first time at startup. A command redraw bypasses quiet hours; scheduled
rotation does not. The art redraw key is `("art", id, box)`, where `box` is the
piece's effective crop box (see "Crop boxes").

Crop boxes: the hub publishes per piece, in `art-index.json`, a saved `crop` and
an automatic `auto_crop` (each `{x, y, w, h}` as fractions of the UPRIGHT picture,
or null; contract in the hub's `docs/cross-repo-features.md`, "Art index file" and
"Frame crop"). `artsync` keeps them for every mirrored piece in
`paths.state/art-crops.json` (`{"pieces": {id: {"crop", "auto_crop"}}}`, written
atomically and only when it changed, pruned to the pieces on the frame; a missing,
malformed or out-of-range box is stored as null and never fatal). `ArtLibrary`
attaches them to each `ArtPiece` (`crop`, `auto_crop`, and `box`, which is `crop`
else `auto_crop`). The art screen cuts `box` from the upright image
(`load_piece_image` applies `ImageOps.exif_transpose`, so an SMB file that still
carries an orientation tag crops on the same grid as the hub), rounds the edges to
pixels, resizes to 800x480 with Lanczos, then `dither_to_panel`. `detail_crop` is
now only the fallback, for a piece with no valid box or when cutting the box
fails (logged once per piece). Eligibility: a piece with a valid saved `crop` is
eligible whatever its aspect and `art.min_aspect`; an `auto_crop` never makes a
piece eligible. A crop cannot override the folder switches: folders the hub has
switched off are not mirrored, so their pieces are not on the frame at all (Ente
stays exempt from `min_aspect` as before). Redraw: after each art push the app
records the piece id and effective box in `paths.state/art-drawn.json`. When the
piece on the panel is the recorded one but its box differs (a crop saved, edited
or removed, the last falling back to `auto_crop`), the decision is forced, so it
redraws on the next cycle even in quiet hours or under a pin, without moving the
rotation place. The art redraw key is `("art", id, box)`. A piece with no record
(the first run after an upgrade, or a different piece than the last drawn) is
never forced, so boxes appearing for every piece cause no storm. A crop redraw is
not a command: `pending` and `applied_seq` are untouched, and the mirror
(`frame.png`, `frame.json`) is rewritten as for any push.

Art shape: the display rotates only pieces at least `art.min_aspect` times wider
than tall (default 1.3); narrower pieces stay in the library but are skipped.
`ArtLibrary` caches each image's aspect so the filter does not decode every
image each cycle. The exception is Ente albums: a piece whose id starts with
`ente-` (`ente-<albumId>/<fileId>.jpg`, the hub's read-only mirror of an Ente
Photos album) is exempt from `min_aspect`, so tall Ente pieces rotate and can be
shown (`art.is_landscape_exempt`; a top-level file is never exempt). A piece with a
saved `crop` is exempt too (see "Crop boxes"). Without a published box the art
screen cover-crops with a detail-aware window (`screens/common.detail_crop`, now
the fallback only) that slides the crop along the overflowing axis toward the
busiest region, so a subject near an edge is not cut; the hub's `auto_crop` is a
port of that window, pinned by golden tests on generated pictures
(`tests/test_screens_art_crop.py`). The
`nightstand art fetch` helper discards a downloaded work below `--min-aspect`
(default 1.1, matching the hub's rotation cutoff `settings.min_aspect`) before
writing it, counting it as "skipped (shape)". It also discards a work too faint
to read on the six-ink panel, counting it as "skipped (faint)": the image is
reduced to a grayscale thumbnail and its 2nd-percentile luma measured, and a
work whose darkest few percent is still lighter than the floor (150 of 255) is
dropped. This is calibrated so a graphite drawing like the Met Klimt "Two Women
Reclining" (darkest tone 169) is skipped while an ordinary painting is kept. It
also discards a work too drab to see, counting it as "skipped (drab)": it
computes the Hasler and Suesstrunk colorfulness metric
(`M = sqrt(sd_rg^2 + sd_yb^2) + 0.3 * sqrt(mean_rg^2 + mean_yb^2)`, with
`rg = R - G` and `yb = 0.5(R + G) - B`) on a small downscale and drops a work
scoring below `--min-colorfulness` (default 25, `0` disables it). Calibrated from
the live library: black-and-white etchings and lithographs (Hogarth, Daumier,
Goya) score about 8 to 14 and the drabbest prints up to about 20, while clearly
colorful paintings score 33 and up. All three filters run for every source
(`met`, `aic`, `commons`).

The helper also reads Wikimedia Commons (`--source commons`), where `--query` is
an artist name: it finds paintings through the `Paintings by <artist>` category
and its subcategories, keeps only files whose license metadata (imageinfo
extmetadata) says public domain, skips names the metadata marks as drawings,
sketches, or photographs, and downloads the ~3000px thumbnail rather than the
full original.

## Partial refresh

The `pi` extra pins `inky==2.7.0`, the first release with partial refresh for the
Spectra 6 7.3 inch panel (`inky_e673.py`). Versus 2.6.0 the full-refresh path is
unchanged for us: the border register is now `(border_colour << 5) | 0x1F` with the
default white border, which is the same `0x3F` byte as before; the speeds
(`NORMAL`, `MEDIUM`, `FAST`), `set_image` (saturation 0.5) and `show()` are the
same. `set_border` now really sets the border; nightstand never calls it.

`InkyDisplay.push_region(image, box, *, speed=Speed.NORMAL)` takes the full 800x480
image of the NEW screen and a `(left, top, right, bottom)` box. It calls
`set_image`, `set_region`, `show`, then `reset_region` (also on error). Only the box
redraws. Pure helpers in `display.py`:

- `normalize_region(box, size)` clamps to the panel, refuses an empty box
  (`ValueError`) and rounds x outward to a multiple of 4. That is the driver's rule
  (it snaps window columns with `c0 & ~3` and `c1 | 3`); rows need no alignment.
- `plan_redraw(changed_boxes, size, full_threshold=0.5)` returns `("none",)`,
  `("region", box)` (the aligned bounding box of all changed boxes) or `("full",)`
  when that box is more than 50 percent of the panel or all of it.

Speed is the `Speed` enum, never a raw value. The owner chose NORMAL for tile
redraws: measured on a frame, a full refresh takes 30.5 s at NORMAL (23.8 MEDIUM,
16.0 FAST) and a partial one takes as long (30.3 s) but only the region changes.
Full pushes keep the driver default (NORMAL).

`RegionPusher.push(display, image, plan)` applies a plan. A region push that raises
is replaced by one full push of the same image: logged once per outage, never
retried or looped, and a failing full push propagates as before. `app.push_planned`
runs a plan and then writes the whole-frame mirror (`frame.png`, `frame.json`) for
the new image; `pending` and `applied_seq` are untouched. The board screen
uses it (see "Boards").

Ghosting backstop: `RegionPusher(state_file)` turns a region plan into a full push
after `MAX_CONSECUTIVE_REGIONS = 12` region pushes in a row, and when the last full
push is older than `FULL_REFRESH_MAX_AGE_S = 4 * 3600` (both constants in
`display.py`, changed in code only). The counters live in memory and in the state
file (build it as `RegionPusher(cfg.paths.state / "region-state.json")`), so a
restart does not reset them; a missing or bad file counts as "full needed now". The
board engine additionally does its own scheduled full redraw every 3
hours and at window start; the display layer's limits are only the backstop.

Hardware check: run `sudo systemctl stop nightstand` first (two processes must not
drive one panel) and `sudo systemctl start nightstand` after.
`NIGHTSTAND_ALLOW_REGION_TEST=1 nightstand display region-test x0 y0 x1 y1` pushes a grid base (a full refresh), then a colored pattern in the box by
partial refresh. It is a hidden developer command and refuses to run without the
variable, since it flashes the panel for about a minute.

## Boards

A board is a layout of blocks the hub defines (`boards` in `frame-control.json`)
and schedules per frame. Everything that decides what is shown, when, and how it
reaches the panel lives in `boards/` (`spec.py`, `layouts.py`, `shown.py`,
`redraw.py`), `rules.py` (the schedule and precedence), `sources/boarddata.py` and
`screens/board.py`. The looks of the blocks live in `screens/blocks/` (see "Block renderers").

`boards/spec.py` is the hub's table (layouts, which block fits which size, limits).
`tests/fixtures/boardspec-table.json` is a byte copy of the hub's
`tests/python/fixtures/boardspec-table.json`, and `test_boards_spec` asserts the
module equals it, so drift fails CI. Refresh the fixture from the hub when the
table changes. `boards/layouts.py` holds each slot rectangle in panel pixels
(12 px margin, 12 px gaps); a test pins every rectangle to the approved mockup.

**Schedule.** A schedule entry is `{id, board, days, start, end,
alternate_art_minutes}` on the frame's own local clock. A window may wrap midnight
and belongs to its start day (Sunday 22:00 to 06:00 runs into Monday morning).
Entries naming a board that no longer exists are skipped. With
`alternate_art_minutes: n` the window alternates in phases of n minutes anchored at
the window start, board first; the art phase shows the art screen (the board when
there is no art). Outside every window nothing changes.

**Precedence** (`rules.decide`), first match wins:

| rule | screen |
|---|---|
| live or recently final game (any board path) | game |
| `show_board` hold in force (board exists, `now < hold_until`) | that board |
| board pin (board exists, pin not expired) | the pinned board |
| any other pin | that pin's screen, as before |
| inside a schedule window, board phase | the entry's board (outranks morning weather and now playing) |
| inside a window, art phase | art |
| otherwise | the existing priority list |

A missing board (deleted, or a hand edit) skips its rule and falls through. The
decision's redraw key is `("board", id, epoch)`; the epoch names the window
instance (`("window", entry id, start)`), the hold (`("hold", seq)`) or the pin
(`("pin", seq)`), so a new window, hold or pin counts as a board change.

**Show now.** `art-control.json` command `show_board` (`board`, `hold_until`, ten
minutes after issue) shows that board until `hold_until`, then the schedule
resumes. It bypasses the gap and quiet hours as commands do, is never replayed (the
`seq` bookkeeping is the art command's: a first sight at startup is a baseline, except
a `show_board` whose hold is still in the future, which is honoured, pinned or not),
and confirms with `applied_seq` once the board is on the panel. `pending` follows
the existing rules (`changing` before the push, `failed` on error, `waiting` with
reason `game`, `pin` or `screen` when another screen holds the frame). The hold is
capped to ten minutes from the frame's first sight, so a clock behind the hub's cannot
stretch it; one already over reports `pending` failed. It also runs under an art pin.
The hold is held in memory only: a restart inside the ten minutes forgets it.

**Show now and weather.** The loop reads the art control before it decides on the
forecast fetch, so a `show_board` seen for the first time counts as a hold for
`_boards_need_weather` in the same cycle. A first show-now whose board has a
weather block and whose weather value is still stale does not push until the
forecast is present or 25 seconds (`HOLD_WEATHER_WAIT`) have passed since the
frame first saw the command; then it pushes with what it has (the stale look is
the honest fallback). The wait is a decision retried each 10 second cycle, never
a sleep, and a clock that stepped back ends it. While waiting, `pending` reads
`changing`. When the forecast arrives under a held board whose weather tile was
drawn stale, that change bypasses the gap once per hold: it is the planner's
`urgent` flag, raised by the event id `weather:<hold seq>` (kept in
`board-drawn.json` `consumed` like the garage and printer events). Scheduled and
pinned boards never raise it; the forecast fetch already leads them by 30
minutes.

**Pin.** A pin with `what: "board"` shows its board until `until` and bypasses the
schedule. It still obeys the gap. A new pin (higher `seq`) redraws once in quiet
hours; if the gap holds that redraw back, it stays forced until it is drawn.

**Gap and quiet hours.** Nothing redraws within `gap_minutes` (5 to 60, default 5,
this frame's own) of the last push of any screen, except an urgent event (the garage
opening, a print failing) or a show-now. An urgent event is detected only between
two fresh values: the printer's `urgent` going from null to `"print_failed"` (a
cancelled print has `urgent` null and is never urgent), or the garage going from
closed or closing to opening or open. A stale flip or a restart cannot fire one:
the consumed event id (`failed_at`, `since`) is kept in `board-drawn.json`. A print that fails while the drawn tile is stale is keyed by its `failed_at` (without one, only a fresh not-yet-urgent tile can fire it, keyed by the `as_of` minute). Quiet hours hold every board redraw,
urgent ones too, except a show-now and a pin change; a game still updates.

**Shown values** (`boards/shown.py`). Each block's data reduces to a small hashable
value, and a slot redraws only when its value changes:

| block | value changes when |
|---|---|
| calendar | no calendar is linked yet (`calendars == []`, shown as the marker `("calendar-empty",)`, which differs from every other value so the first calendar redraws the tile), the visible events change (start, title hash, calendar) for the slot's count (3 wide, 6 large), the all-day set (sorted by start, title hash, calendar), a calendar's colour or stale flag changes (one entry per id, the first in sorted order), an event moves onto the next local day or off it (the "Tmrw" flag, flips once at local midnight in the frame's zone), an event comes within 10 minutes of starting ("soon"), or starts ("now"): two flips per event |
| garage | the state (open, closed, opening, closing), link, obstruction or lockout changes |
| litter | the state word, the drawer or litter level in 10% steps, drawer full, or online changes |
| printer | the state, percent (10% steps), minutes left (15 minute steps), online, the urgent flag, or the age bucket of a finished or failed print (15 minutes up to 2 hours, then hours, then days) changes; on a slot 250 px or more tall, also a hash of the job name (a rename redraws a large tile only; the urgent flag stays the last element) |
| claude | a gauge (`five_hour`, `weekly`) moves a whole percent (exact, rounded) or its reset time changes by a minute; the planner paces these (see "Claude pacing") |
| temp (indoor) | the whole degree, the target or the mode changes |
| weather | the forecast's current temperature, description, high or low changes, or the sky passes sunset or sunrise (a night flag from the forecast's own `daily` sunrise and sunset, so the one request is unchanged) |
| time | the render time passes a quarter hour |
| marker | the health marker appears or clears: a pseudo slot with its own corner box, so the mirror never diverges from the panel |

A stale block (`now - as_of > stale_after_s`, `as_of` missing, or `data` null; the
forecast after two hours without a fetch) keeps its last value: its shown value is
`("stale", minute of the last good data, the live value of that data)`, so the wrapped
value is the same reduced, bucketed value the live block would have. When `data` is
null there is nothing to keep and the value is `("stale", None)` (the envelope's
moving `as_of` never counts). Going stale and coming back each count as a change.

The kept value is a frozen snapshot: it is reduced with `now = as_of` (the printer's
age bucket, the calendar's ended events, "Now", "Soon" and "Tmrw" are all computed
at the last good time) and the renderer draws it with the same clock. So a stale
tile redraws only when the wrapped value or the as_of minute changes, never because
the clock ran. An offline printer (`online: false`) is a live "Offline" tile while
its data is fresh (about three minutes after the hub marks it offline). Once it
goes stale the kept value reads online, so the tile shows its last state and
percent under the strip. Urgent events are never raised from a stale value, and a
failure already drawn under a stale tile is not an event when the block returns.

Every reducer is total: numbers must be finite and under 1e9, a bad calendar id is
dropped, and a reducer that raises reads as stale (`("stale", None)`). The Claude
block is pinned with the hub and the Mac feed: `blocks.claude.data = {"limits":
[{"id": "five_hour" | "weekly", "label": "5 hours" | "Week", "percent": int 0 to 100
(percent used), "resets_at": ISO-8601 with offset}]}`, `stale_after_s` 600, `data: null` when there is none. Unknown ids are
ignored and a missing or invalid gauge shows "no data". Printer data follows the hub's
printer block (`state`, `percent`, `minutes_left`, `urgent`, `online`, `finished_at`,
`failed_at`). Unknown keys read as absent and a wrong type reads as null.

**Redraws** (`boards/redraw.py`). The planner compares the new values with the ones
last drawn and returns none, one region, or a full redraw. Changed values wait for
the gap and go out in one push: the bounding box of the changed tiles through
`display.plan_redraw`, which becomes a full redraw when it covers more than 50
percent of the panel. A new board, a new window, hold or pin, a layout change or a
missing record is a full redraw. A full redraw happens at least every three hours
while a board is up (`BOARD_FULL_REFRESH_S`); `RegionPusher` keeps its own backstop
(12 regions in a row, 4 hours). A tile push blocks for about 30 seconds like a full
one. A clock that stepped back (a stamp more than a minute ahead of now, in memory or in
`board-drawn.json`) never blocks a push: it is planned full and the stamps reset; the
data poller treats a negative elapsed time as due. Any other screen reaching the panel
forgets the board record. A missed
`frame-control.json` read keeps using the last good boards and schedule for 15
minutes, so a hub blip does not flip a board to art and back.

**Claude pacing.** The Claude tile shows the exact percent, so its value changes
often. The planner (`redraw._minor_claude`) holds a change that only moves a
percent inside its color band (green under 70, yellow 70 to 89, red from 90, reset
times unchanged, data present both times) until `CLAUDE_MIN_MINUTES` (15) have passed
since the last push (the frame's own gap still applies on top). The held tile rides
along when another tile redraws. A band crossing, a new reset time, data appearing or
going, an urgent event, a show-now and a clock that stepped back are never held.

**State files** (in `paths.state`): `board-drawn.json` (the board key, layout, drawn
shown values, last push and last full times; atomic; bad or missing means a full
redraw next) and `region-state.json` (the `RegionPusher` counters).

**Never logged.** Event titles and every block value stay out of the logs. The
calendar reducer hashes a title (SHA-256, first 8 hex characters) for its key only;
renderer failures log the block type, never the exception text; pushes log the
board id, the push kind and the plan.

**Mirror.** A board push writes `frame.png` and `frame.json` with `screen: "board"`
like any push. Weather for a weather block is fetched as the morning screen does
(the shared city from `frame-control.json`) only while a board
that is up or about to be has a weather block: the board of a schedule window active
now or opening within 30 minutes, the pinned board, or the held board.

### Block renderers

One module per block type in `screens/blocks/`, each with `look(view, slot,
context)` (body color, header band tint, plate, band text) and `render(draw, tile,
view, context)`, registered in `BLOCK_LOOKS` and `BLOCK_RENDERERS`. `draw_tile`
draws the tile, then the renderer fills it. `kit.py` holds `Pen` (draw plus
bundled Inter), fitting, ellipsis, pills and the drawn glyphs. The look is the
approved mockup ported to PIL at the same geometry.

| block | what shows | states |
|---|---|---|
| time | the render time floored to 15 minutes ("6:45" with a small "PM"), weekday pill, date | none (the frame's clock) |
| weather | icon from the description, temperature, condition, High and Low | sky tint body (clear, cloud, rain); from sunset to sunrise a clear sky draws a crescent moon with two stars and partly cloudy a moon behind a cloud, every other kind keeps its icon; no sunrise or sunset reads as day |
| temp | thermometer, whole degrees, target pill | mercury red heating, blue cooling, black holding; no target hides the pill |
| garage | house front with the door, state word, one line | open is a yellow tile, an obstruction a red one; lockout and no link replace the line |
| litter | cat head, state word, drawer bar, litter bar, online dot | drawer bar yellow from 90 percent or drawer full; litter bar yellow under 20; red dot and "Offline" when offline |
| calendar (large, wide) | all-day strip, the events the slot lists (3 wide, 6 large), each with a 12 hour time and a small AM or PM ("1:30 PM", "8:15 AM"), "Tmrw" for a later local day (also on the wide slot), calendar color dot, ellipsized title | first row inverse; red "Now" chip for a running event, yellow "Soon" chip within 10 minutes; hollow dot for a stale calendar; "No events"; with no calendar linked yet (the hub sends `as_of` null and `calendars: []`) the tile is live, not stale: normal "Today" header and the body "No calendars yet", on the wide slot too |
| printer | progress ring, state word, time left or how long ago, layers glyph | printing blue, paused yellow, finished green check, failed a red tile, idle empty ring, offline ("Offline", "No link") |
| claude | Claude orange header band (title white with a solid black outline) over a white body, two gauges (5 hours, Week) with percent used and reset time | green under 70, yellow from 70, red from 90; "No data" per gauge; dials in large and wide, bars in small |

A renderer reads only its shown value (`boards/shown.py`) and the stale flag, so
two documents with equal shown values draw identical pixels (a test per block).
The one exception is what a value cannot carry: calendar titles (the visible
events come from `shown.calendar_items`, the same function the reducer keys, so
the order and the cut agree). Calendar colors and stale flags are in the value, and
so is a hash of the printer job name on a large slot. Consequences of the rule: no "closed for 3 h"
on the garage, no last visit on the litter box, no feels-like on the weather, no
day bar on the calendar, because none is in the shown value and the clock alone
must not change pixels. The calendar shows the name of no calendar (the hub sends
an id and a color only).

**Clock format.** Every time on a board is 12 hour with AM or PM, in the frame's
zone, from `text.clock12_parts` (`("6:45", "PM")`) and `text.clock12` (`6:45 PM`):
no padded hour, 12 AM at midnight, 12 PM at noon, no locale and never `%p`. Plain
text uses `clock12` (the stale strip, the stale body "since 9:12 AM", and the Claude
reset lines "resets 6:45 PM", "Thu 8:00 AM"). Where the digits carry the tile, `Pen.clock`
draws the digits at full size and AM or PM beside them at 60 percent, its top level
with the digits (superscript style): the time block, the calendar rows on every
slot, and the wide band. The time block's digits shrink to fit digits plus suffix.
In the calendar the dot and title start clear of the widest clock the font can draw
(`widest_clock`, "10:44 AM"), which costs a large row about 20 px of title; with a
Now or Soon chip the first row title can therefore fall to the 14 px floor, which is
accepted. `Tmrw` stacks over the time on large rows; on the wide band it sits inline
after the dot, and stacks over the time only when a Now or Soon chip would cover it
(an event just after midnight).

A time is never truncated with an ellipsis. Strips fall back as above. The stale body
shrinks its line to the 12 px floor, then drops "since". A Claude reset drops
"resets", then ":00" on the hour ("Thu 8 AM"); a weekly reset never loses its
weekday, so the large 352 dials and the wide band dials narrow to leave room, and the
wide band draws both reset lines at one size. The all-day strip and band meta carry a
title, not a time. The shown values are unchanged (the time block keeps the 15 minute
floor; calendar and stale values carry the instant), so the format never triggers a
redraw. A frame that already shows a calendar or Claude tile in the old format keeps
it after the deploy until that block's shown value changes; only the time block
changes every 15 minutes. `text.clock_time` (no suffix) remains for the now-playing
"ends 9:46" line only, which is not a board.

**Dither and the one palette.** Every tint is drawn as an ordered Bayer 8x8
dither of the six inks (`screens/blocks/tints.py`). `TARGETS` is the only table
of non-ink colors (sky, header bands, Claude orange `#d97757`, bar tracks, the
sample calendar colors); a test fails if a hex color appears anywhere else under
`screens/`. A renderer draws a tint as its exact target RGB (`T("sky_clear")`) and
`render_board` calls `apply_tints` just before the six-color snap, replacing those
pixels by the pattern. The pattern phase is the absolute screen pixel, so equal
colors match across tiles and a partial redraw leaves no seam. The ink mix of
each target (up to three inks, a split of 64 cells chosen by OKLab error in
linear light over the panel's muted inks) is a precomputed table, pinned to the
search by `tests/test_tints.py` (`FULL_TINT_CHECK=1` checks every row).
A calendar's own color arrives at run time, so `Tints` (one per render) runs the
coarse search (`RUNTIME_STEP = 4` of the 64 cells, deterministic, about 7 ms a color on a laptop, a bounded `lru_cache` of 64) for it and its 72 percent light variant. Text,
rules, outlines and state colors (lit gauge segments, mercury, red failed and
yellow open tiles) stay solid inks. A tile never draws a color outside the six.

**Stale look.** A stale block with a kept value draws its normal body from the wrapped
value (the same look and renderer as a live tile, so the body equals the live tile
pixel for pixel) under a flat yellow strip "Title: no data since 9:12 AM" (12 hour with AM or PM,
the minute of the last good data in the frame's zone, from the stale shown value only).
The strip never leaves the tile: when the label does not fit at the 12 px floor it
falls back to "Title: no data 9:12 AM", then "Title: stale", then the title alone.
A block with no data (null `data`, a shown value that does not belong to it, a
malformed wrapped value, or a renderer that raised) keeps the tile under the strip
"Title: stale" with "No data" in the body. It is never blank and never raises on null,
wrong-typed, NaN, huge or missing data (seeded hostile-data tests, 10,000 events).

**Never drawn or logged.** Event titles and the printer job name are never
logged (a renderer failure logs the block type only). The job name is drawn on a
large slot only (height 250 px or more), never on a wide or small slot; only its
hash is in the shown value, and only for a large slot, so a rename redraws a large
tile and nothing else.

**Deferred mockup items.** Tracked follow-up, not built: each needs one bucketed
field in its reducer so the equal-value, equal-pixel rule holds. Garage "for 3 h"
(the door `since` through `age_bucket`, as the printer does), litter "last visit"
(the same bucket), weather feels-like (a whole degree) and the calendar day bar (it needs event
ends and a now line, so the clock would drive it). Calendar name chips wait for the
hub to send names (it sends an id and a color only). Each is a reducer change, so
each costs one full redraw after an upgrade.

Calendar times and the "Tmrw" day flag use the frame's zone: set `[location] timezone` for DST-exact calendar times (without it the zone is the current UTC offset, which can be an hour off on the day the clocks change).

Samples: `uv run python scripts/render_board_samples.py OUT_DIR` renders the
boards from invented data (`tests/blocksamples.py`).

## Preview entry

`nightstand.preview` is the pure entry the hub pins to draw a draft board for the
Edit board page. `render_preview(draft, board_data, forecast, now, tz)` takes the
draft (`{"layout", "slots"}`), the decoded `board-data.json`, the decoded
Open-Meteo response (either may be `None`), an aware `now` and a zone, and returns
a frozen `PreviewResult(image, slots)`: the 800x480 muted-panel image
(`simulate_panel`) and one of `"live"`, `"stale"` or `"none"` per slot. A draft that
does not parse raises `PreviewError`. It reads no config, writes no state, makes no
network call and reads no disk outside the package (the fonts), so the same inputs
give the same pixels as the frame loop: both go through `boards.views.build_views`
and `screens.board.render_board`. `forecast_url(lat, lon, tz)` is the Open-Meteo URL
(one query, shared with `weather.fetch_forecast` through `weather.forecast_params`),
and `render_revision()` is a SHA-256 over the `.py` and `.ttf` files named in
`REVISION_PATHS` (the screens, boards, palette, text and fonts, plus `preview.py` and
the `sources/` modules `weather`, `boarddata` and `framecontrol` that decide what a
tile says), so the hub's pin check can tell a render change from an unrelated one. A
test imports the entry in a clean interpreter and fails when a loaded module is
neither covered nor on its short ignore list, so a new render dependency must be added
to `REVISION_PATHS`. `framecontrol.parse_board` is the public board validator.

The hub's `snaphouse-board-preview` service installs this package as a git pin.
The contract is `tests/fixtures/preview-contract/` (`draft.json`,
`board-data.json`, `forecast.json`, `meta.json` with the clock and zone, and
`expected.png`), all invented data, built by `scripts/make_preview_fixture.py`.
snaphouse keeps a byte copy at `tests/python/fixtures/board-preview/`, and both repos
render it with a 3 percent glyph tolerance. Rule: a PR that changes any golden image
or the look of a board is followed by a snaphouse PR that bumps the pin and refreshes
the fixture copy. Regenerate the fixture only after a deliberate visual change.

## External hosts (allowlist)

nightstand reaches only these hosts, all keyless public APIs or the LAN hub.
Keep this list current when a data source is added, and send nothing
identifying in any request (no name, email, address, or home location).

- `house.local` (the hub): the now-playing file (`now-playing.json`), the cover
  images it points to (same-origin `/cover/...` paths), and the art library, all
  on the LAN. The frame reads now-playing only from `now-playing.json`; it makes
  no snapserver JSON-RPC call. The hub resolves all artwork now, so the frame
  does no album-cover lookup of its own (MusicBrainz and the Cover Art Archive
  left this list). For art the frame follows the hub's `snaphouse-artadmin`
  service: the sync timer reads `art-index.json` (the whole library) and mirrors
  the pieces in enabled folders via each piece's `/art/...` url, and the display
  loop reads `art-control.json` each cycle for the rotation interval, which
  folders rotate, and the next/previous/show commands. Both are keyless
  same-origin GETs; a missing or bad file falls back to the local config and
  changes nothing. `art-control.json` also carries an additive `frames` map,
  `{"<frame id>": {"rotate_minutes", "folders_enabled"}}`. This frame reads only
  its own entry (its id is `[frame] id`, the same id the command filter uses):
  each key is taken from the entry when valid, else from the shared `settings`,
  else the local config, so a hub with no `frames` key or no entry for this frame
  behaves as before, another frame's entry never applies, a malformed `frames`
  value is ignored, and a bad entry key falls back for that key only.
  `min_aspect` stays shared. This supersedes the old flat `/art/` autoindex sync.
  A command carries an optional `frame`: the frame acts on it only when `frame` is absent or
  `null` (the compatible default, every frame) or equals this frame's own id
  (`[frame] id`, defaulting to the hostname), so a command aimed at one frame
  never moves another. The "Art index file" and "Art control file" contracts are
  in the hub's `docs/cross-repo-features.md`. The display loop also reads
  `frame-control.json` each cycle (same `snaphouse-artadmin` service, keyless
  same-origin GET) for the frame settings and this frame's own quiet hours and
  pin; a missing, stale, or malformed file falls back to the local config and no
  pin. The shared settings (`settings`, applied to every frame) are the
  now-playing kinds the frame shows (`music`, `podcast`, `audiobook`; default
  `["music"]`, so podcasts and audiobooks stay off the frame unless enabled), the
  quiet-hours window, the morning-weather window and its on/off flag, and the
  weather location (`weather_location`: `null`, or a `name`, `latitude`,
  `longitude`, and IANA `timezone`; coordinates are city-level, rounded to two
  decimals by the hub). A valid `weather_location` replaces the local
  `[location]` for the forecast only (its request coordinates, its request
  timezone, and the forecast's displayed times); a missing, null, or
  out-of-range value keeps the local `[location]`. The weather city's timezone
  never reaches the schedule clock: quiet hours, the morning window, and redraw
  gating stay on the frame's own local timezone (the local config, else the
  system zone), so a city in another zone cannot shift when the panel sleeps or
  wakes. Each frame also carries its own slice in the control file's `frames` map,
  keyed by the inventory frame ids: its own quiet-hours override (`null` to keep
  the shared window, `{"enabled": false}` for no quiet hours, or a `{"start",
  "end"}` window) and its own pin, so silencing or pinning one frame never moves
  another. A document with no `frames` map is the old single-frame shape, whose
  top-level `pin` the frame treats as the nightstand's, so the nightstand keeps
  working whichever side updates first. The frame derives a now-playing category
  from the track's `kind` and `genre` (`rules.category`) to apply the kinds
  filter. A track with nothing but a title (no artist, album, genre, or
  duration, as some phone apps send over Bluetooth) is category `unknown`, which
  is never an enabled kind, so it stays off the frame unless a now-playing pin
  is active. The pin holds one screen (the art piece, the weather, or now playing)
  for a while or until unpinned, ignoring the normal schedule; a new pin (a higher
  `seq`) redraws once even in quiet hours, a live game still wins over a pin, and a
  pinned art piece that has been deleted falls back to the schedule. The "Frame
  control file" contract is in the hub's `docs/cross-repo-features.md`.
  `frame-control.json` also carries the boards and this frame's schedule and gap
  (see "Boards"), and `art-control.json` the `show_board` command. The frame also
  reads `board-data.json` (the hub's `snaphouse-boards` service, same host, keyless
  same-origin `GET /board-data.json`, no request data at all) every 30 seconds, only
  while a board is on screen or due within two minutes, and never otherwise. A
  failure keeps the last document. The "Board data file" contract is in the hub's
  `docs/cross-repo-features.md`.
- `statsapi.mlb.com`: the MLB Stats API, for the schedule and the game feed.
- `midfield.mlbstatic.com`: team logos. MLB serves a ready-made 150x150 PNG spot
  logo at `/v1/team/{id}/spots/150`, so no SVG rasterizer (cairosvg) is needed.
  Logos are fetched on first use and cached under `paths.cache/logos/`, never
  committed.
- `api.open-meteo.com`: the Open-Meteo forecast API, for the morning weather. No
  key or account. Only city-level coordinates from the untracked local config go
  in the request, never the household's real location. The recorded fixture has
  its latitude, longitude, elevation, and timezone fields stripped.
- The LAN status endpoints in `health.urls` (the hub and each Pi, e.g.
  `http://<host>.local/status.json`): polled for the system-health marker. Each
  serves the shared machine-status schema (see the hub's
  `docs/cross-repo-features.md`). GET only, nothing identifying in the request.
- `collectionapi.metmuseum.org`, `images.metmuseum.org`, `api.artic.edu`,
  `www.artic.edu`: the museum open-access APIs the `nightstand art fetch` helper
  reads to gather public-domain works into the art share. The Met search and
  object lookups use `collectionapi.metmuseum.org` and its images download from
  `images.metmuseum.org`; the Art Institute search uses `api.artic.edu` and its
  IIIF images download from `www.artic.edu`. Reached only by that hand-run
  helper, never by the display loop. Keyless and public; the only request data
  is the owner's search text, nothing identifying.
- `commons.wikimedia.org`, `upload.wikimedia.org`: Wikimedia Commons, read by
  the `nightstand art fetch` helper for public-domain paintings by a named
  artist. The MediaWiki API (`commons.wikimedia.org/w/api.php`) returns the
  category members, license metadata, and thumbnail URLs; the thumbnails
  download from `upload.wikimedia.org`. Reached only by that hand-run helper,
  never by the display loop. Keyless and public; the request carries the
  project's descriptive User-Agent (the public repo URL, nothing personal) and
  the owner's artist query, nothing identifying.

## The six-color rule

The panel renders only six colors: black, white, red, yellow, green, blue.
Everything shown must reduce to these. Use `palette.to_six_colors` for rendered
UI (snaps to the nearest pure color, no dithering) and `palette.dither_to_panel`
for photographs and album art (Floyd-Steinberg dither). `palette.simulate_panel`
shows how a design will read on the muted panel when previewing on a Mac.

## Testing

Test-driven development: write the failing test, watch it fail, then implement.
Run the focused test while iterating and the full suite before committing.
Fixtures should be recorded real responses where a data source is involved.

Golden image tests compare a render against a stored PNG via `assert_golden`
(in `tests/conftest.py`). Renders snap to the six pure panel colors, so a
golden and a fresh render match exactly on the same machine. Across machines
they can differ by a few glyph-edge pixels, because FreeType anti-aliases text
differently on arm64 (a dev Mac) and x86_64 (CI) before the snap (measured at
about 0.27% of pixels), so the comparison tolerates up to 0.5% of pixels
differing. Regenerate goldens on any
architecture with `UPDATE_GOLDENS=1 uv run pytest`, then open each PNG and check
it before committing. Failures write the actual render and an amplified diff
under the git-ignored `tests/golden/_out/`.

## No em dashes

Do not use em dashes anywhere: not in code, comments, docs, UI copy, commit
messages, or pull request text. Use a period, a colon, a semicolon, commas, or
parentheses instead.

## This is a multi-repo system

`nightstand` is one repo among several. A feature usually spans repos, and the
seams (the API contract with the hub, config, deploy, and each repo's docs) are
where a change ships half-wired. Before calling a change done, cover its full
cross-repo surface. The repo map, the seams, and the definition of done are in
the hub repo: `snaphouse/docs/cross-repo-features.md`. See also `CONTRIBUTING.md`.
