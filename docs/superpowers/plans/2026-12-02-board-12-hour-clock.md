# Board 12 hour clock with am/pm

Owner decision (2026-12-02): every time on a board is 12 hour with AM or PM.

1. `text.clock12_parts` and `text.clock12`: pure, no locale, no `%p`. `H:MM` plus
   `AM` or `PM`, midnight 12 AM, noon 12 PM, no padded hour.
2. `Pen.clock` draws the digits at full size and the suffix at 60 percent beside
   them (top aligned, superscript style). Used where a full `1:30 PM` does not fit
   at the digit size: the time block, calendar rows, wide band, Claude resets.
3. The stale strip and the stale body use `clock12` as plain text; the fallback
   chain keeps its order and the strip never leaves the tile.
4. Shown values are untouched (the 15 minute floor, instants not strings).
5. Tests: formatter table, width and bounds per block and slot, dense/six/
   two-wide-four/focus pixel checks with the longest times, goldens regenerated.
6. Samples, AGENTS.md, PR.
