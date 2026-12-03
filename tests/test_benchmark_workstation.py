from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "tools/benchmark_workstation.py"


def _load_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("benchmark_workstation", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


MOD = _load_module()


def test_summarize_samples_stats_and_validation() -> None:
    s1 = MOD.summarize_samples([4.2])
    assert s1.n == 1
    assert s1.min_ms == 4.2
    assert s1.median_ms == 4.2
    assert s1.p95_ms == 4.2
    assert s1.stddev_ms == 0.0

    s_multi = MOD.summarize_samples([1.0, 2.0, 3.0, 4.0, 10.0])
    assert s_multi.n == 5
    assert s_multi.min_ms == 1.0
    assert s_multi.median_ms == 3.0
    assert s_multi.max_ms == 10.0
    assert s_multi.p95_ms > 4.0
    assert s_multi.stddev_ms > 0.0

    with pytest.raises(ValueError, match="empty"):
        MOD.summarize_samples([])


def test_probe_workstation_snapshot_synthetic_sysfs_and_proc(tmp_path: Path) -> None:
    meminfo = tmp_path / "meminfo"
    meminfo.write_text(
        "MemTotal:       16259072 kB\nMemAvailable:    8192000 kB\n"
        "SwapTotal:       8130560 kB\nSwapFree:        6144000 kB\n",
        encoding="utf-8",
    )
    cpuinfo = tmp_path / "cpuinfo"
    cpuinfo.write_text("processor\t: 0\nmodel name\t: AMD Ryzen 9 5900X 12-Core Processor\n")
    os_release = tmp_path / "os-release"
    os_release.write_text('PRETTY_NAME="HorneroOS"\n', encoding="utf-8")
    sched_ext = tmp_path / "sched_ext"
    sched_ext.mkdir()
    (sched_ext / "state").write_text("disabled\n", encoding="utf-8")
    drm = tmp_path / "drm"
    (drm / "card1/device").mkdir(parents=True)
    (drm / "card1/device/vendor").write_text("0x10de\n", encoding="utf-8")

    def fake_which(name: str) -> str | None:
        if name in {"systemd-run", "systemctl", "horneroctl"}:
            return f"/usr/bin/{name}"
        return None

    def fake_run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if "--help" in argv:
            return subprocess.CompletedProcess(
                argv, 0, stdout="  x86-64-v3 (supported, searched)\n  x86-64-v2 (supported)\n"
            )
        if "list-unit-files" in argv:
            return subprocess.CompletedProcess(
                argv, 0, stdout="app-agents.slice static -\napp-games.slice static -\n"
            )
        return subprocess.CompletedProcess(argv, 3, stdout="inactive\n")

    snap = MOD.probe_workstation_snapshot(
        meminfo_path=meminfo,
        cpuinfo_path=cpuinfo,
        os_release_path=os_release,
        sched_ext_dir=sched_ext,
        drm_dir=drm,
        which_fn=fake_which,
        run_fn=fake_run,
    )
    assert snap.cpu_model == "AMD Ryzen 9 5900X 12-Core Processor"
    assert snap.os_pretty_name == "HorneroOS"
    assert snap.mem_total_mib == 15878
    assert snap.mem_available_mib == 8000
    assert snap.gpu_devices == ("card1 (NVIDIA)",)
    assert snap.sched_ext_supported is True
    assert snap.sched_ext_state == "disabled"
    assert snap.effective_scheduler == "eevdf (native)"
    assert snap.user_slices_present["app-agents.slice"] is True
    assert snap.user_slices_present["app-games.slice"] is True
    assert snap.user_slices_present["app-studio.slice"] is False
    assert snap.conflicting_services_active == ()

    # Flip sched_ext to active scx_lavd and verify detection
    (sched_ext / "state").write_text("enabled\n", encoding="utf-8")
    (sched_ext / "root").mkdir()
    (sched_ext / "root/ops").write_text("lavd_1.0\n", encoding="utf-8")
    snap_scx = MOD.probe_workstation_snapshot(
        meminfo_path=meminfo,
        cpuinfo_path=cpuinfo,
        os_release_path=os_release,
        sched_ext_dir=sched_ext,
        drm_dir=drm,
        which_fn=fake_which,
        run_fn=fake_run,
    )
    assert snap_scx.effective_scheduler == "sched_ext:lavd_1.0"


def test_audit_workstation_sysctls_matches_and_restore_commands(tmp_path: Path) -> None:
    proc_sys = tmp_path / "proc_sys"
    (proc_sys / "vm").mkdir(parents=True)
    (proc_sys / "vm/swappiness").write_text("180\n", encoding="utf-8")
    (proc_sys / "vm/max_map_count").write_text("65530\n", encoding="utf-8")

    audit = MOD.audit_workstation_sysctls(
        profiles_path=REPO_ROOT / "profiles/performance-profiles.json",
        proc_sys_root=proc_sys,
    )
    by_key = {row["key"]: row for row in audit}
    assert by_key["vm.swappiness"]["observed"] == "180"
    assert by_key["vm.swappiness"]["matches_target"] is True
    assert "vm.swappiness=60" in by_key["vm.swappiness"]["restore_command"]
    assert by_key["vm.max_map_count"]["observed"] == "65530"
    assert by_key["vm.max_map_count"]["matches_target"] is False


def test_build_agent_worker_systemd_command_enforces_caps() -> None:
    cmd = MOD.build_agent_worker_systemd_command(unit_name="test-agent-unit", duration_seconds=2.5)
    assert cmd[:4] == ["systemd-run", "--user", "--scope", "--quiet"]
    assert "--unit=test-agent-unit" in cmd
    assert "CPUQuota=400%" in cmd
    assert "MemoryHigh=512M" in cmd
    assert "MemoryMax=768M" in cmd
    assert "MemorySwapMax=0" in cmd
    assert "CPUWeight=50" in cmd
    assert "IOWeight=50" in cmd


def test_measure_horneroctl_and_compositor_probes(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if "perf" in argv or "security" in argv:
            return subprocess.CompletedProcess(argv, 2, stdout="", stderr="unknown command")
        return subprocess.CompletedProcess(argv, 0, stdout='{"ok": true}\n', stderr="")

    cli_res = MOD.measure_horneroctl_probes(
        horneroctl_path="/usr/bin/horneroctl",
        samples=3,
        run_fn=fake_run,
    )
    assert cli_res["status"] == "measured"
    assert cli_res["probes"]["version"]["status"] == "measured"
    assert cli_res["probes"]["version"]["summary"]["n"] == 3
    assert cli_res["probes"]["perf_status"]["status"] == "unsupported_by_installed_cli"

    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    snap = MOD.WorkstationSnapshot(
        hostname="test-host",
        kernel_release="7.3.6-arch1-2",
        os_pretty_name="HorneroOS",
        cpu_model="Test CPU",
        cpu_cores=8,
        cpu_isa_tiers=("x86-64-v3",),
        mem_total_mib=16384,
        mem_available_mib=12000,
        swap_total_mib=4096,
        swap_free_mib=4096,
        gpu_devices=("card0 (AMD)",),
        sched_ext_supported=True,
        sched_ext_state="disabled",
        effective_scheduler="eevdf (native)",
        scx_tools_available={"scxctl": False},
        systemd_run_available=True,
        horneroctl_path="/usr/bin/horneroctl",
        qs_path="/usr/bin/qs",
        hyprctl_path="/usr/bin/hyprctl",
        user_slices_present={"app-agents.slice": True},
        conflicting_services_active=(),
    )
    comp = MOD.measure_compositor_shell_probes(snapshot=snap, samples=2, run_fn=fake_run)
    assert comp["wayland_session_detected"] is False
    assert comp["probes"]["hyprctl_version"]["status"] == "unavailable_headless"
    assert comp["probes"]["quickshell_debug_dump"]["status"] == "unavailable_headless"


def test_cli_dry_run_writes_json_and_markdown(tmp_path: Path) -> None:
    out_json = tmp_path / "out/workstation-plan.json"
    out_md = tmp_path / "out/workstation-plan.md"
    res = subprocess.run(
        [
            sys.executable,
            str(SCRIPT_PATH),
            "--dry-run",
            "--samples",
            "5",
            "--cli-samples",
            "3",
            "--output-json",
            str(out_json),
            "--output-md",
            str(out_md),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert out_json.is_file()
    assert out_md.is_file()

    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert data["schema_version"] == "hornero-workstation-benchmark/v1"
    assert data["mode"] == "dry-run"
    assert data["executed"] is False
    assert data["benchmarks"] is None
    assert len(data["sysctl_audit"]) == 9
    assert any(g["gate"] == "GATE-HOST-BOOT" for g in data["unbooted_kernel_gates"])

    md = out_md.read_text(encoding="utf-8")
    assert "Unbooted Kernel / Scheduler Gates" in md
    assert "not_measured_on_metal" in md

    bad = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--dry-run", "--samples", "0"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad.returncode == 2
