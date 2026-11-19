"""The verification entry point must not report success after a failed gate."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.fixture
def harness():
    path = Path(__file__).resolve().parents[1] / "scripts" / "check.py"
    spec = importlib.util.spec_from_file_location("check_harness", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("gate_exit", "source_changed", "expected_exit"),
    [(0, False, 0), (4, False, 1), (0, True, 1)],
)
def test_harness_preserves_failure_and_detects_source_changes(
    harness, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
    gate_exit: int, source_changed: bool, expected_exit: int,
) -> None:
    output = tmp_path / "reports"
    monkeypatch.setattr(sys, "argv", ["check.py", "--profile", "lint", "--output-dir", str(output)])
    monkeypatch.setattr(harness, "git_output", lambda *args: "test-head")
    fingerprints = iter([
        {"source.py": "before"},
        {"source.py": "after" if source_changed else "before"},
    ])
    monkeypatch.setattr(harness, "source_manifest", lambda: next(fingerprints))

    def run(command, **kwargs):
        assert command[1:] == ["-m", "ruff", "check", "."]
        kwargs["stdout"].write("Synthetic gate output\n")
        return subprocess.CompletedProcess(command, gate_exit)

    monkeypatch.setattr(harness.subprocess, "run", run)
    assert harness.main() == expected_exit
    report = json.loads((output / "summary.json").read_text(encoding="utf-8"))
    assert report["passed"] is (expected_exit == 0)
    assert report["source_unchanged"] is not source_changed
    assert report["steps"][0]["exit_code"] == gate_exit
    assert "Synthetic gate output" in (output / "lint.log").read_text(encoding="utf-8")


def test_harness_records_unavailable_tool_as_failure(
    harness, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    output = tmp_path / "reports"
    monkeypatch.setattr(sys, "argv", ["check.py", "--profile", "lint", "--output-dir", str(output)])
    monkeypatch.setattr(harness, "git_output", lambda *args: "test-head")
    monkeypatch.setattr(harness, "source_manifest", lambda: {})

    def unavailable(*args, **kwargs):
        raise FileNotFoundError("tool unavailable")

    monkeypatch.setattr(harness.subprocess, "run", unavailable)
    assert harness.main() == 1
    report = json.loads((output / "summary.json").read_text(encoding="utf-8"))
    assert report["passed"] is False
    assert report["error"] == "tool unavailable"
