import json
from pathlib import Path

import pytest

from hornero_playground.checks import main


def test_benchmark_checks(
    monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(Path(__file__).resolve().parents[1])
    assert main(["benchmarks"]) == 0
    marker, report = capfd.readouterr().out.split("\n", 1)
    assert marker == "COMPETITIVE-MATRIX-OK"
    plan = json.loads(report)
    assert plan["mode"] == "dry-run"
    assert plan["executed"] is False
