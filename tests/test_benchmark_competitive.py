from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "tools/benchmark_competitive.py"
MATRIX_PATH = REPO_ROOT / "distributions/competitive-matrix.json"
MARKDOWN_PATH = REPO_ROOT / "distributions/competitive-comparison.md"
BASELINE_PATH = REPO_ROOT / "distributions/benchmarks/colibri-baseline.json"


def _load_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("benchmark_competitive", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


MOD = _load_module()


def test_committed_competitive_matrix_and_markdown_pass_check() -> None:
    res = subprocess.run(
        [
            sys.executable,
            str(SCRIPT_PATH),
            "--check",
            "--matrix",
            str(MATRIX_PATH),
            "--output-md",
            str(MARKDOWN_PATH),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert "COMPETITIVE-MATRIX-OK" in res.stdout


def test_zero_fabrication_invariant_rejects_unmeasured_metrics() -> None:
    matrix = json.loads(MATRIX_PATH.read_text(encoding="utf-8"))
    assert MOD.validate_competitive_matrix(matrix) == []

    forged = json.loads(json.dumps(matrix))
    for entry in forged["distributions"]:
        if entry["id"] == "nobara":
            entry["live_host_benchmarks"]["metrics"] = {"fake_fps": 240}
    errors = MOD.validate_competitive_matrix(forged)
    assert any("nobara" in e and "metrics=null" in e for e in errors)


def test_colibri_baseline_evidence_bundle_truthfulness() -> None:
    assert BASELINE_PATH.is_file()
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    assert baseline["schema_version"] == "hornero-workstation-benchmark/v1"
    assert baseline["executed"] is True
    assert baseline["host"]["hostname"] == "colibri"
    assert "5900X" in baseline["host"]["cpu_model"]

    mw = baseline["benchmarks"]["mixed_workload_responsiveness"]
    assert mw["idle_wakeup_jitter"]["summary"]["n"] >= 20
    assert mw["under_capped_load_wakeup_jitter"]["summary"]["n"] >= 20
    ver_probe = baseline["benchmarks"]["horneroctl_cli_latency"]["probes"]["version"]
    assert ver_probe["summary"]["n"] >= 7

    gates = {g["target_id"]: g for g in baseline["unbooted_kernel_gates"]}
    assert gates["linux-cachyos"]["measurement_status"] == "not_measured_on_metal"
    assert gates["linux-cachyos"]["gate"] == "GATE-HOST-BOOT"
    assert gates["linux-cachyos-eac"]["measurement_status"] == "not_measured_on_metal"
    assert gates["linux-cachyos-eac"]["gate"] == "GATE-HOST-BOOT"

    # Refusing dry-run merge preserves truthfulness
    dry_run = json.loads(json.dumps(baseline))
    dry_run["executed"] = False
    matrix = json.loads(MATRIX_PATH.read_text(encoding="utf-8"))
    with pytest.raises(ValueError, match="non-executed"):
        MOD.merge_colibri_baseline(matrix, dry_run)
