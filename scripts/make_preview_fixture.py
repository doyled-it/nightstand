"""Build the preview contract fixture from invented data.

Usage: uv run python scripts/make_preview_fixture.py

Writes ``tests/fixtures/preview-contract/``: ``draft.json``, ``board-data.json``,
``forecast.json``, ``meta.json`` (the clock and zone) and ``expected.png``, the
render of those inputs through ``nightstand.preview.render_preview``. The hub
keeps a byte copy of the folder and renders it with its own test. Every value is
invented (the calendar titles come from ``tests/blocksamples.py``, the forecast is
the recorded Open-Meteo response with its coordinates stripped). Rerun it only
after a deliberate change to how boards look, then bump the hub's pin and copy.
"""

from __future__ import annotations

import json
import shutil
import sys
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))

from blocksamples import LA, NOW, doc_for  # noqa: E402
from nightstand import preview  # noqa: E402

OUT = ROOT / "tests" / "fixtures" / "preview-contract"
FORECAST = ROOT / "tests" / "fixtures" / "openmeteo" / "forecast.json"

BLOCKS = ["calendar", "time", "weather", "garage", "litter", "printer", "claude"]
STALE = {"litter"}  # one stale tile, so the stale look is part of the contract


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    draft = {
        "layout": "dense",
        "slots": [{"block": name, "options": {}} for name in BLOCKS],
    }
    blocks = {}
    for name in ("calendar", "garage", "litter", "printer", "claude"):
        age = timedelta(hours=3) if name in STALE else timedelta(minutes=1)
        blocks[name] = {
            "as_of": (NOW - age).isoformat(),
            "stale_after_s": 600,
            "data": doc_for(name, NOW),
        }
    board_data = {"blocks": blocks}
    meta = {"now": NOW.isoformat(), "tz": str(LA)}
    for name, doc in (("draft", draft), ("board-data", board_data), ("meta", meta)):
        (OUT / f"{name}.json").write_text(json.dumps(doc, indent=2) + "\n")
    shutil.copyfile(FORECAST, OUT / "forecast.json")
    forecast = json.loads(FORECAST.read_text())
    result = preview.render_preview(draft, board_data, forecast, NOW, LA)
    result.image.convert("P", palette=1).save(OUT / "expected.png", optimize=True)
    print(f"wrote {OUT} ({result.slots})")


if __name__ == "__main__":
    main()
