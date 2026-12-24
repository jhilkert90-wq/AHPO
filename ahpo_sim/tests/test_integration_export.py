"""Tests for the export archive (the Home Assistant independent part)."""
from __future__ import annotations

import csv
import io
import json
import zipfile
from datetime import datetime, timezone

import pytest

# Importing the HW tests installs the package stubs.
from ahpo_sim.tests import test_integration_hw_strategy  # noqa: F401
from custom_components.adaptive_hydraulic_optimizer.core import export_archive

T0 = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)


def test_archive_contains_history_state_and_decisions(tmp_path) -> None:
    decisions = tmp_path / "decisions"
    decisions.write_text('{"a": 1}\n', encoding="utf-8")
    target = tmp_path / "new" / "export.zip"
    rows = export_archive.write_archive(
        target, [(T0, "input.outdoor_temp", "1,5"), (T0, "output.status", "wartet: Fühler")],
        {"days": 14, "name": "Wärme"}, decisions,
    )
    assert rows == 2
    with zipfile.ZipFile(target) as archive:
        table = list(csv.reader(io.StringIO(archive.read("history.csv").decode("utf-8"))))
        assert json.loads(archive.read("ahpo_state.json")) == {"days": 14, "name": "Wärme"}
        assert archive.read("decisions.jsonl") == b'{"a": 1}\n'
    assert table == [
        ["time", "signal", "value"],
        ["2026-12-24T12:00:00.000+00:00", "input.outdoor_temp", "1,5"],
        ["2026-12-24T12:00:00.000+00:00", "output.status", "wartet: Fühler"],
    ]


def test_failed_export_keeps_the_previous_file(tmp_path) -> None:
    target = tmp_path / "export.zip"
    export_archive.write_archive(target, [], {}, tmp_path / "missing")
    before = target.read_bytes()

    def broken():
        yield (T0, "x", "1")
        raise RuntimeError("database")

    with pytest.raises(RuntimeError):
        export_archive.write_archive(target, broken(), {})
    assert target.read_bytes() == before
    assert list(tmp_path.iterdir()) == [target]
