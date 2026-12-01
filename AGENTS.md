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
  screens/      one module per screen (art, now_playing, game, ...)
  sources/      one module per data source (hubnowplaying, mlb, weather, ...)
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
the new image; `pending` and `applied_seq` are untouched. Nothing in the loop uses
it yet (the board engine comes later).

Ghosting backstop: `RegionPusher(state_file)` turns a region plan into a full push
after `MAX_CONSECUTIVE_REGIONS = 12` region pushes in a row, and when the last full
push is older than `FULL_REFRESH_MAX_AGE_S = 4 * 3600` (both constants in
`display.py`, changed in code only). The counters live in memory and in the state
file (build it as `RegionPusher(cfg.paths.state / "region-state.json")`), so a
restart does not reset them; a missing or bad file counts as "full needed now". The
board engine (next PR) additionally does its own scheduled full redraw every 3
hours and at window start; the display layer's limits are only the backstop.

Hardware check: run `sudo systemctl stop nightstand` first (two processes must not
drive one panel) and `sudo systemctl start nightstand` after.
`NIGHTSTAND_ALLOW_REGION_TEST=1 nightstand display region-test x0 y0 x1 y1` pushes a grid base (a full refresh), then a colored pattern in the box by
partial refresh. It is a hidden developer command and refuses to run without the
variable, since it flashes the panel for about a minute.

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
