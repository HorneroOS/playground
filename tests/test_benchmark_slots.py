from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "tools/benchmark_slots.py"


def _load_benchmark_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("benchmark_slots", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


MOD = _load_benchmark_module()


def _all_tools_present(_name: str) -> str:
    return f"/usr/bin/{_name}"


def test_probe_host_capabilities_synthetic_proc_and_devices(tmp_path: Path) -> None:
    meminfo = tmp_path / "meminfo"
    meminfo.write_text(
        "MemTotal:       65536000 kB\n"
        "MemFree:        10240000 kB\n"
        "MemAvailable:   52428800 kB\n",
        encoding="utf-8",
    )
    kvm_dev = tmp_path / "kvm"
    kvm_dev.write_text("", encoding="utf-8")
    dri_dir = tmp_path / "dri"
    dri_dir.mkdir()
    (dri_dir / "card0").write_text("", encoding="utf-8")
    (dri_dir / "renderD128").write_text("", encoding="utf-8")

    caps = MOD.probe_host_capabilities(
        meminfo_path=meminfo,
        cpu_cores=16,
        kvm_path=kvm_dev,
        dri_dir=dri_dir,
        which_fn=_all_tools_present,
    )
    assert caps.mem_total_mib == 64000
    assert caps.mem_available_mib == 51200
    assert caps.cpu_cores == 16
    assert caps.kvm_available is True
    assert caps.virgl_available is True
    assert caps.render_nodes == (str(dri_dir / "renderD128"),)
    assert caps.systemd_run_available is True
    assert caps.qemu_available is True
    assert caps.qemu_img_available is True


def test_headroom_virgl_vs_llvmpipe_and_max_slots_cap() -> None:
    virgl_host = MOD.HostCapabilities(
        mem_total_mib=65536,
        mem_available_mib=60000,
        cpu_cores=16,
        kvm_available=True,
        virgl_available=True,
        render_nodes=("/dev/dri/renderD128",),
        systemd_run_available=True,
        qemu_available=True,
        qemu_img_available=True,
    )
    virgl_headroom = MOD.compute_headroom(virgl_host, max_slots=8, ram_mb=4096, vcpus=2)
    # usable_ram = 48000 MiB // 5296 MiB = 9; usable_vcpus = 12.8 // 2.1 = 6 -> ceiling 6
    assert virgl_headroom.per_slot_cgroup_mb == 5296
    assert virgl_headroom.threads_per_slot == 2.1
    assert virgl_headroom.max_slots_by_ram == 9
    assert virgl_headroom.max_slots_by_cpu == 6
    assert virgl_headroom.safe_host_ceiling == 6
    assert virgl_headroom.planned_slots == 6
    assert virgl_headroom.eligible_for_live_run is True
    assert virgl_headroom.gate_reasons == ()

    # Capped explicitly below safe_host_ceiling via --max-slots
    capped = MOD.compute_headroom(virgl_host, max_slots=3, ram_mb=4096, vcpus=2)
    assert capped.safe_host_ceiling == 6
    assert capped.planned_slots == 3

    # Without VirGL, llvmpipe requires 4.0 threads/slot -> 12.8 // 4.0 = 3 slots
    llvmpipe_host = MOD.HostCapabilities(
        mem_total_mib=65536,
        mem_available_mib=60000,
        cpu_cores=16,
        kvm_available=True,
        virgl_available=False,
        render_nodes=(),
        systemd_run_available=True,
        qemu_available=True,
        qemu_img_available=True,
    )
    llvmpipe_headroom = MOD.compute_headroom(llvmpipe_host, max_slots=8, ram_mb=4096, vcpus=2)
    assert llvmpipe_headroom.threads_per_slot == 4.0
    assert llvmpipe_headroom.max_slots_by_cpu == 3
    assert llvmpipe_headroom.planned_slots == 3
    assert llvmpipe_headroom.planned_slots < virgl_headroom.planned_slots


def test_headroom_gating_no_kvm_low_ram_and_low_cpu() -> None:
    no_kvm = MOD.HostCapabilities(
        mem_total_mib=65536,
        mem_available_mib=60000,
        cpu_cores=16,
        kvm_available=False,
        virgl_available=True,
        render_nodes=("/dev/dri/renderD128",),
        systemd_run_available=True,
        qemu_available=True,
        qemu_img_available=True,
    )
    gated_kvm = MOD.compute_headroom(no_kvm)
    assert gated_kvm.planned_slots == 0
    assert gated_kvm.eligible_for_live_run is False
    assert any("/dev/kvm" in r for r in gated_kvm.gate_reasons)

    low_ram = MOD.HostCapabilities(
        mem_total_mib=8192,
        mem_available_mib=4096,
        cpu_cores=16,
        kvm_available=True,
        virgl_available=True,
        render_nodes=("/dev/dri/renderD128",),
        systemd_run_available=True,
        qemu_available=True,
        qemu_img_available=True,
    )
    gated_ram = MOD.compute_headroom(low_ram, ram_mb=4096)
    assert gated_ram.max_slots_by_ram == 0
    assert gated_ram.planned_slots == 0
    assert gated_ram.eligible_for_live_run is False
    assert any("MemAvailable" in r for r in gated_ram.gate_reasons)

    low_cpu = MOD.HostCapabilities(
        mem_total_mib=32768,
        mem_available_mib=24000,
        cpu_cores=2,
        kvm_available=True,
        virgl_available=False,
        render_nodes=(),
        systemd_run_available=True,
        qemu_available=True,
        qemu_img_available=True,
    )
    gated_cpu = MOD.compute_headroom(low_cpu, ram_mb=4096, vcpus=2)
    assert gated_cpu.max_slots_by_cpu == 0
    assert gated_cpu.planned_slots == 0
    assert gated_cpu.eligible_for_live_run is False
    assert any("CPU headroom" in r for r in gated_cpu.gate_reasons)


def test_build_benchmark_plan_systemd_run_and_ovmf_contract(tmp_path: Path) -> None:
    ovmf_code = tmp_path / "OVMF_CODE.4m.fd"
    ovmf_vars = tmp_path / "OVMF_VARS.4m.fd"
    qcow2 = tmp_path / "horneroos.qcow2"
    ovmf_code.write_bytes(b"code")
    ovmf_vars.write_bytes(b"vars")
    qcow2.write_bytes(b"qcow2")

    host = MOD.HostCapabilities(
        mem_total_mib=32768,
        mem_available_mib=28000,
        cpu_cores=8,
        kvm_available=True,
        virgl_available=True,
        render_nodes=("/dev/dri/renderD128",),
        systemd_run_available=True,
        qemu_available=True,
        qemu_img_available=True,
    )
    plan = MOD.build_benchmark_plan(
        host=host,
        qcow2_path=qcow2,
        max_slots=4,
        ram_mb=4096,
        vcpus=2,
        ovmf_code_path=ovmf_code,
        ovmf_vars_path=ovmf_vars,
        work_dir=tmp_path / "bench",
    )

    assert plan["schema_version"] == "hornero-slot-benchmark/v1"
    assert plan["mode"] == "dry-run"
    assert plan["executed"] is False
    assert plan["locally_benchmarked_slots"] is None
    assert plan["qcow2_exists"] is True
    assert plan["slot_profile"]["render_mode"] == "virgl"
    # usable_ram = 22400 // 5296 = 4; usable_vcpus = 6.4 // 2.1 = 3 -> 3 slots
    assert plan["headroom"]["planned_slots"] == 3
    assert len(plan["slots"]) == 3

    first_cmd = plan["slots"][0]["command"]
    assert first_cmd[:4] == ["systemd-run", "--user", "--scope", "--quiet"]
    assert "--unit=hornero-bench-slot-1" in first_cmd
    assert "MemoryMax=5296M" in first_cmd
    assert "MemorySwapMax=0" in first_cmd
    assert "qemu-system-x86_64" in first_cmd
    assert "-enable-kvm" in first_cmd
    assert "virtio-vga-gl,id=hxgpu0,xres=1280,yres=800" in first_cmd
    assert "egl-headless,gl=on" in first_cmd
    assert "user,id=net0,restrict=on" in first_cmd
    assert f"if=pflash,format=raw,readonly=on,file={ovmf_code}" in first_cmd


def test_cli_dry_run_outputs_valid_json_schema_and_file(tmp_path: Path) -> None:
    out_json = tmp_path / "nested" / "bench-plan.json"
    fake_qcow2 = tmp_path / "horneroos-0.2.0.qcow2"
    fake_qcow2.write_bytes(b"stub")

    res = subprocess.run(
        [
            sys.executable,
            str(SCRIPT_PATH),
            "--dry-run",
            "--qcow2",
            str(fake_qcow2),
            "--max-slots",
            "4",
            "--ram-mb",
            "4096",
            "--vcpus",
            "2",
            "--output-json",
            str(out_json),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert out_json.is_file()

    stdout_data = json.loads(res.stdout)
    file_data = json.loads(out_json.read_text(encoding="utf-8"))
    assert stdout_data == file_data

    required_top_keys = {
        "schema_version",
        "mode",
        "executed",
        "locally_benchmarked_slots",
        "qcow2_path",
        "qcow2_exists",
        "slot_profile",
        "host_capabilities",
        "headroom",
        "systemd_run_example",
        "bare_metal_execution",
        "slots",
    }
    assert required_top_keys.issubset(stdout_data.keys())
    assert stdout_data["schema_version"] == "hornero-slot-benchmark/v1"
    assert stdout_data["mode"] == "dry-run"
    assert stdout_data["executed"] is False
    assert stdout_data["locally_benchmarked_slots"] is None
    assert stdout_data["qcow2_path"] == str(fake_qcow2)
    assert stdout_data["qcow2_exists"] is True
    assert "systemd-run" in stdout_data["systemd_run_example"]
    assert "MemorySwapMax=0" in stdout_data["systemd_run_example"]


def test_live_mode_refuses_when_missing_qcow2_or_ineligible_host(tmp_path: Path) -> None:
    missing_qcow2 = tmp_path / "does-not-exist.qcow2"
    res = subprocess.run(
        [
            sys.executable,
            str(SCRIPT_PATH),
            "--qcow2",
            str(missing_qcow2),
            "--max-slots",
            "2",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 2
    assert "error:" in res.stderr

    real_qcow2 = tmp_path / "present.qcow2"
    real_qcow2.write_bytes(b"stub")
    no_kvm_host = MOD.HostCapabilities(
        mem_total_mib=65536,
        mem_available_mib=60000,
        cpu_cores=16,
        kvm_available=False,
        virgl_available=False,
        render_nodes=(),
        systemd_run_available=True,
        qemu_available=True,
        qemu_img_available=True,
    )
    with pytest.raises(RuntimeError, match="Refusing live benchmark"):
        MOD.run_live_benchmark(host=no_kvm_host, qcow2_path=real_qcow2, settle_seconds=1.0)


def test_compute_headroom_rejects_invalid_arguments() -> None:
    host = MOD.HostCapabilities(
        mem_total_mib=16384,
        mem_available_mib=12000,
        cpu_cores=8,
        kvm_available=True,
        virgl_available=False,
        render_nodes=(),
        systemd_run_available=True,
        qemu_available=True,
        qemu_img_available=True,
    )
    with pytest.raises(ValueError, match="max_slots"):
        MOD.compute_headroom(host, max_slots=0)
    with pytest.raises(ValueError, match="ram_mb"):
        MOD.compute_headroom(host, ram_mb=512)
    with pytest.raises(ValueError, match="vcpus"):
        MOD.compute_headroom(host, vcpus=0)
    with pytest.raises(ValueError, match="host_reserve_fraction"):
        MOD.compute_headroom(host, host_reserve_fraction=0.95)
