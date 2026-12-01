# Board engine plan

One PR: everything that decides what the frame shows and when, plus the generic
board canvas and the time block. Block looks come later (N3).

Tasks, each test first:

1. `boards/spec.py` and `boards/layouts.py`, pinned to the hub fixture and the
   mockup geometry.
2. Sources: `framecontrol` (boards, schedule, gap, board pin), `artcontrol`
   (`show_board`), `boarddata` (poll, staleness).
3. `rules.decide`: schedule windows, alternation, hold, pin, precedence.
4. `boards/shown.py`: shown-value reducers and urgent detection.
5. `boards/redraw.py`: the planner and its persisted state.
6. `screens/board.py`: canvas, time block, placeholders, goldens.
7. `app.py`: board screen kind, pushes through `RegionPusher`, mirror and
   `applied_seq`, weather fetch gating.
8. AGENTS.md "Boards" and the allowlist paragraph.

Decisions are recorded in the PR body and the epic report.
