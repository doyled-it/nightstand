# Stale tiles keep their last value

Owner decision: a stale block keeps its last value under the yellow strip.

1. Shown value: a stale block with data becomes `("stale", as_of minute, live value)`;
   null data stays `("stale", None)`. The weather block wraps its last forecast.
   Test first: a reducer table per block (live, stale with data, null data, back to live).
2. Renderer: `_draw_slot` rebuilds the live view from the wrapped value and runs the
   normal look and renderer, with a yellow strip "Title: no data since HH:MM". A
   malformed wrapped value falls back to the "No data" look. Test first: the stale
   tile equals the live tile below the strip, differs from the null-data tile.
3. Planner: no code change (values compare by equality). Tests pin one push going
   stale, a redraw on a kept-value change, and a redraw on return.
4. Goldens regenerated with `UPDATE_GOLDENS=1` and inspected. AGENTS.md updated.
