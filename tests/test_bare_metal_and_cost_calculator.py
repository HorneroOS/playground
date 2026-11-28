from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_bare_metal_iac_and_dry_run() -> None:
    bm = REPO_ROOT / "infra/bare-metal"
    required_files = [
        "hornero-playground-orchestrator.service",
        "hornero-playground-reaper.service",
        "hornero-playground-reaper.timer",
        "Caddyfile",
        "nftables-egress.nft",
        "logrotate-hornero-playground",
        "deploy-bare-metal.sh",
        "README.md",
    ]
    for name in required_files:
        assert (bm / name).is_file(), f"Missing bare-metal file: {name}"

    nft_text = (bm / "nftables-egress.nft").read_text(encoding="utf-8")
    for pattern in ("169.254.169.254", "100.64.0.0/10", "fc00::/7", "587"):
        assert pattern in nft_text

    svc_text = (bm / "hornero-playground-orchestrator.service").read_text(encoding="utf-8")
    assert "NoNewPrivileges=yes" in svc_text
    assert "ProtectSystem=strict" in svc_text

    deploy = bm / "deploy-bare-metal.sh"
    res = subprocess.run([str(deploy), "--dry-run"], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr
    assert "[dry-run]" in res.stdout

    if shutil.which("shellcheck"):
        sc = subprocess.run(
            ["shellcheck", str(deploy)], capture_output=True, text=True, check=False
        )
        assert sc.returncode == 0, sc.stdout + sc.stderr


def test_cost_calculator_cli_and_all_6_budget_tiers() -> None:
    script = REPO_ROOT / "tools/cost_calculator.py"
    res_json = subprocess.run(
        [sys.executable, str(script), "--concurrent-sessions", "8", "--format", "json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_json.returncode == 0, res_json.stderr
    data = json.loads(res_json.stdout)
    tiers = {t["tier"]: t for t in data["tiers"]}
    assert set(tiers.keys()) == {
        "Sponsored / Free",
        "~$25/mo",
        "~$50/mo",
        "~$100/mo",
        "~$200/mo",
        "On-demand",
    }
    assert tiers["Sponsored / Free"]["viable"] is False
    assert tiers["~$25/mo"]["viable"] is False
    assert tiers["~$50/mo"]["viable"] is True
    assert tiers["~$100/mo"]["viable"] is True
    assert tiers["~$200/mo"]["viable"] is True
    assert tiers["On-demand"]["viable"] is False

    # Verify conservative capacity & explicit validation-tier fields across all tiers
    for tier in tiers.values():
        assert "theoretical_max_slots" in tier
        assert "estimated_conservative_slots" in tier
        assert "estimated_software_render_slots" in tier
        assert tier["locally_benchmarked_slots"] is None
        assert tier["production_validated_slots"] == 0
        assert "NOT YET VALIDATED" in tier["production_validation_status"]
        assert tier["estimated_conservative_slots"] <= tier["theoretical_max_slots"]
        assert tier["estimated_software_render_slots"] <= tier["theoretical_max_slots"]

    # ~$50/mo AX42 (16t, VirGL) must never overclaim 7-10 @ 60 FPS without benchmarks
    ax42 = tiers["~$50/mo"]
    assert ax42["theoretical_max_slots"] == 7
    assert 4 <= ax42["estimated_conservative_slots"] <= 6
    assert 2 <= ax42["estimated_software_render_slots"] <= 4
    assert ax42["estimated_software_render_slots"] < ax42["estimated_conservative_slots"]
    assert "PARTIAL" in ax42["viability_label"]

    res_md = subprocess.run(
        [sys.executable, str(script), "--format", "markdown"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_md.returncode == 0, res_md.stderr
    assert "| Budget Tier |" in res_md.stdout
    assert "Theoretical Max" in res_md.stdout
    assert "Conservative (VirGL / llvmpipe)" in res_md.stdout
    assert "Prod Validated" in res_md.stdout
    assert "UNVIABLE" in res_md.stdout


def test_web_client_preserves_sandbox_and_adds_platform_controls() -> None:
    html = (REPO_ROOT / "browser/web-client/index.html").read_text(encoding="utf-8")
    js = (REPO_ROOT / "browser/web-client/app.js").read_text(encoding="utf-8")

    assert 'sandbox="allow-scripts"' in html
    assert "allow-same-origin" not in html
    assert 'id="resolution-select"' in html
    assert 'value="hd"' in html and 'value="fhd"' in html
    assert 'id="reset-overlay-btn"' in html
    assert 'id="queue-banner"' in html
    assert 'id="maintenance-banner"' in html
    assert 'id="mobile-notice"' in html
    assert "Privacy Notice" in html

    assert "Idempotency-Key" in js
    assert "/reset" in js
    assert "/api/v1/status" in js
    assert "playground_disabled" in js
