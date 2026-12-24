"""Write the data export: one ZIP with the signal history (CSV) and the learned state (JSON)."""
from __future__ import annotations

import csv
import io
import json
import os
import zipfile
from collections.abc import Iterable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

HISTORY_FILE = "history.csv"
STATE_FILE = "ahpo_state.json"
DECISIONS_FILE = "decisions.jsonl"
README_FILE = "README.txt"

README_TEXT = """AHPO data export

history.csv      Every recorded state change: time (ISO 8601, UTC), signal, value.
                 A value holds until the next row of the same signal.
                 input.*  = entities mapped in AHPO, output.* = AHPO's own entities.
ahpo_state.json  Settings, entity mapping, characteristic maps and learned flow balance.
decisions.jsonl  Pump speed decisions (only if the decision log is enabled).
"""


def write_archive(
    target: Path,
    history: Iterable[tuple[datetime, str, str]],
    state: Mapping[str, Any],
    decision_log: Path | None = None,
) -> int:
    """Write the ZIP atomically and return the number of history rows."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    rows = 0
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(README_FILE, README_TEXT)
            archive.writestr(STATE_FILE, json.dumps(state, indent=2, default=str, ensure_ascii=False))
            if decision_log is not None and decision_log.exists():
                archive.write(decision_log, DECISIONS_FILE)
            with archive.open(HISTORY_FILE, "w", force_zip64=True) as raw:
                with io.TextIOWrapper(raw, encoding="utf-8", newline="") as text:
                    writer = csv.writer(text)
                    writer.writerow(("time", "signal", "value"))
                    for time, signal, value in history:
                        writer.writerow((time.isoformat(timespec="milliseconds"), signal, value))
                        rows += 1
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return rows
