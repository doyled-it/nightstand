# inky 2.7.0 and a partial-region push

Groundwork for tile redraws. No board screen and no rules changes here.

## Findings (inky 2.6.0 to 2.7.0, Spectra 6 7.3 inch, `inky_e673.py`)

- New `set_region(x, y, w, h)` and `reset_region()`; `show()` then sends only that window (PTLW, `DRF` partial).
- The driver snaps window columns to 4 (`c0 & ~3`, `c1 | 3`); rows are free. Window data comes from the full buffer.
- CDI now `(border_colour << 5) | 0x1F` with `border_colour = WHITE (1)`: `0x3F`, byte-identical to 2.6.0. Full refresh is unchanged.
- Speed constants (`NORMAL 0x08`, `MEDIUM 0x04`, `FAST 0x07`), `set_image(saturation=0.5)` and `show()` are unchanged.
- `set_border` now really sets the border (we never call it). `Requires-Python` goes to 3.10 (repo is 3.11+). No new runtime dependency (`psutil` is an examples extra).

## Tasks (each: failing test, minimal code, green)

1. `normalize_region(box, size)`: clamp, round x outward to 4, refuse empty.
2. `plan_redraw(changed_boxes, size, full_threshold=0.5)`.
3. `Speed` enum and `InkyDisplay.push_region(image, box, speed=NORMAL)` on a fake driver.
4. `RegionPusher`: region push with one full-push fallback, logged once per outage, never loops.
5. App helper that applies a plan and writes the mirror (`write_mirror`).
6. `nightstand display region-test x0 y0 x1 y1`, gated by `NIGHTSTAND_ALLOW_REGION_TEST=1`.
7. Pin `inky==2.7.0`, `uv lock`, AGENTS.md "Partial refresh".
