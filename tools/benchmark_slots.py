#!/usr/bin/env python3
"""Reproducible multi-slot KVM capacity benchmarker for HorneroOS Playground.

Computes safe host headroom (``MemAvailable``, CPU cores, ``/dev/kvm``, and VirGL
render-node availability) and either emits a ``--dry-run`` execution plan JSON
without launching VMs, or runs staggered ephemeral CoW QCOW2 slots under
``systemd-run --user --scope`` on a dedicated bare-metal KVM host.

Example bare-metal execution (after verifying ``--dry-run`` plan):

    systemd-run --user --scope -p MemoryMax=2G -p MemorySwapMax=0 -- \\
      python3 tools/benchmark_slots.py --dry-run --max-slots 6

    # Dedicated bare-metal host live multi-slot probe (launches real KVM VMs):
    python3 tools/benchmark_slots.py \\
      --qcow2 /var/lib/hornero/horneroos-0.2.0-desktop-qemu-x86_64.qcow2 \\
      --max-slots 6 --ram-mb 4096 --vcpus 2 \\
      --output-json /var/lib/hornero/slot-benchmark-report.json
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "hornero-slot-benchmark/v1"
DEFAULT_QCOW2_PATH = Path("/var/lib/hornero/horneroos.qcow2")
DEFAULT_OVMF_CODE_PATH = Path("/usr/share/OVMF/x64/OVMF_CODE.4m.fd")
DEFAULT_OVMF_VARS_PATH = Path("/usr/share/OVMF/x64/OVMF_VARS.4m.fd")

DEFAULT_RAM_MB = 4096
VIRGL_CGROUP_HEADROOM_MB = 1200  # Matches HorneroOS/qa & QemuKvmAdapter MemoryMax headroom
DEFAULT_VCPUS = 2
DEFAULT_MAX_SLOTS = 8
DEFAULT_HOST_RESERVE_FRACTION = 0.20
DEFAULT_SETTLE_SECONDS = 15.0

VIRGL_EXTRA_THREADS_PER_SLOT = 0.1
LLVMPIPE_MIN_THREADS_PER_SLOT = 4.0


@dataclass(frozen=True, slots=True)
class HostCapabilities:
    """Observed host hardware and hypervisor prerequisites."""

    mem_total_mib: int
    mem_available_mib: int
    cpu_cores: int
    kvm_available: bool
    virgl_available: bool
    render_nodes: tuple[str, ...]
    systemd_run_available: bool
    qemu_available: bool
    qemu_img_available: bool

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["render_nodes"] = list(self.render_nodes)
        return payload


@dataclass(frozen=True, slots=True)
class HeadroomAssessment:
    """Conservative capacity ceiling and gating diagnostics for a host."""

    usable_ram_mib: int
    usable_vcpus: float
    threads_per_slot: float
    per_slot_cgroup_mb: int
    max_slots_by_ram: int
    max_slots_by_cpu: int
    safe_host_ceiling: int
    planned_slots: int
    eligible_for_live_run: bool
    gate_reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["gate_reasons"] = list(self.gate_reasons)
        return payload


def read_proc_meminfo(meminfo_path: Path = Path("/proc/meminfo")) -> tuple[int, int]:
    """Return ``(mem_total_mib, mem_available_mib)`` from ``/proc/meminfo``."""
    mem_total_kib = 0
    mem_available_kib: int | None = None
    mem_free_kib = 0

    for line in meminfo_path.read_text(encoding="utf-8").splitlines():
        if ":" not in line:
            continue
        key, raw_value = line.split(":", 1)
        tokens = raw_value.strip().split()
        if not tokens:
            continue
        with contextlib.suppress(ValueError):
            val_kib = int(tokens[0])
            if key == "MemTotal":
                mem_total_kib = val_kib
            elif key == "MemAvailable":
                mem_available_kib = val_kib
            elif key == "MemFree":
                mem_free_kib = val_kib

    if mem_available_kib is None:
        mem_available_kib = mem_free_kib
    return (mem_total_kib // 1024, mem_available_kib // 1024)


def probe_host_capabilities(
    *,
    meminfo_path: Path = Path("/proc/meminfo"),
    cpu_cores: int | None = None,
    kvm_path: Path = Path("/dev/kvm"),
    dri_dir: Path = Path("/dev/dri"),
    which_fn: Callable[[str], str | None] = shutil.which,
) -> HostCapabilities:
    """Inspect local host RAM, CPU cores, KVM, VirGL render nodes, and required binaries."""
    mem_total_mib, mem_available_mib = read_proc_meminfo(meminfo_path)
    cores = cpu_cores if cpu_cores is not None else (os.cpu_count() or 1)
    kvm_available = kvm_path.exists() and os.access(kvm_path, os.R_OK | os.W_OK)

    render_nodes: list[str] = []
    if dri_dir.is_dir():
        for entry in sorted(dri_dir.iterdir()):
            if entry.name.startswith("renderD") and os.access(entry, os.R_OK | os.W_OK):
                render_nodes.append(str(entry))

    return HostCapabilities(
        mem_total_mib=mem_total_mib,
        mem_available_mib=mem_available_mib,
        cpu_cores=max(1, int(cores)),
        kvm_available=kvm_available,
        virgl_available=bool(render_nodes),
        render_nodes=tuple(render_nodes),
        systemd_run_available=which_fn("systemd-run") is not None,
        qemu_available=which_fn("qemu-system-x86_64") is not None,
        qemu_img_available=which_fn("qemu-img") is not None,
    )


def compute_headroom(
    host: HostCapabilities,
    *,
    max_slots: int = DEFAULT_MAX_SLOTS,
    ram_mb: int = DEFAULT_RAM_MB,
    vcpus: int = DEFAULT_VCPUS,
    host_reserve_fraction: float = DEFAULT_HOST_RESERVE_FRACTION,
) -> HeadroomAssessment:
    """Compute safe concurrent slot headroom and gating reasons for the given host."""
    if max_slots < 1:
        raise ValueError("max_slots must be >= 1")
    if ram_mb < 1024:
        raise ValueError("ram_mb must be >= 1024")
    if vcpus < 1:
        raise ValueError("vcpus must be >= 1")
    if not (0.0 <= host_reserve_fraction < 0.9):
        raise ValueError("host_reserve_fraction must be in [0.0, 0.9)")

    usable_ratio = 1.0 - host_reserve_fraction
    usable_ram_mib = int(host.mem_available_mib * usable_ratio)
    per_slot_cgroup_mb = ram_mb + VIRGL_CGROUP_HEADROOM_MB
    max_slots_by_ram = usable_ram_mib // per_slot_cgroup_mb

    usable_vcpus = round(host.cpu_cores * usable_ratio, 2)
    if host.virgl_available:
        threads_per_slot = round(float(vcpus) + VIRGL_EXTRA_THREADS_PER_SLOT, 2)
    else:
        threads_per_slot = max(float(vcpus), LLVMPIPE_MIN_THREADS_PER_SLOT)

    max_slots_by_cpu = int(usable_vcpus // threads_per_slot)
    safe_host_ceiling = max(0, min(max_slots_by_ram, max_slots_by_cpu))

    gate_reasons: list[str] = []
    if not host.kvm_available:
        gate_reasons.append(
            "KVM device (/dev/kvm) is absent or lacks read/write permissions; "
            "live KVM execution is blocked."
        )
    if max_slots_by_ram < 1:
        gate_reasons.append(
            f"Insufficient MemAvailable ({host.mem_available_mib} MiB): "
            f"usable headroom {usable_ram_mib} MiB < {per_slot_cgroup_mb} MiB per-slot cgroup cap."
        )
    if max_slots_by_cpu < 1:
        gate_reasons.append(
            f"Insufficient CPU headroom ({host.cpu_cores} cores): "
            f"usable {usable_vcpus} threads < {threads_per_slot} threads/slot."
        )

    hardware_eligible = host.kvm_available and safe_host_ceiling >= 1
    planned_slots = min(max_slots, safe_host_ceiling) if hardware_eligible else 0

    if not host.systemd_run_available:
        gate_reasons.append("systemd-run not found in PATH for cgroup memory-capped slot scopes.")
    if not host.qemu_available:
        gate_reasons.append("qemu-system-x86_64 not found in PATH.")
    if not host.qemu_img_available:
        gate_reasons.append("qemu-img not found in PATH.")

    eligible_for_live_run = (
        planned_slots >= 1
        and host.kvm_available
        and host.systemd_run_available
        and host.qemu_available
        and host.qemu_img_available
    )

    return HeadroomAssessment(
        usable_ram_mib=usable_ram_mib,
        usable_vcpus=usable_vcpus,
        threads_per_slot=threads_per_slot,
        per_slot_cgroup_mb=per_slot_cgroup_mb,
        max_slots_by_ram=max_slots_by_ram,
        max_slots_by_cpu=max_slots_by_cpu,
        safe_host_ceiling=safe_host_ceiling,
        planned_slots=planned_slots,
        eligible_for_live_run=eligible_for_live_run,
        gate_reasons=tuple(gate_reasons),
    )


def build_slot_systemd_command(
    *,
    slot_index: int,
    overlay_path: Path,
    qmp_sock: Path,
    serial_log: Path,
    ram_mb: int,
    vcpus: int,
    virgl_available: bool,
    ovmf_code_path: Path = DEFAULT_OVMF_CODE_PATH,
    vars_path: Path | None = None,
) -> list[str]:
    """Build exact ``systemd-run --user --scope`` + ``qemu-system-x86_64`` argv for one slot."""
    memory_max_mb = ram_mb + VIRGL_CGROUP_HEADROOM_MB
    unit_name = f"hornero-bench-slot-{slot_index}"
    gpu_device = (
        "virtio-vga-gl,id=hxgpu0,xres=1280,yres=800"
        if virgl_available
        else "virtio-vga,id=hxgpu0,xres=1280,yres=800"
    )
    display_arg = "egl-headless,gl=on" if virgl_available else "none"

    argv = [
        "systemd-run",
        "--user",
        "--scope",
        "--quiet",
        f"--unit={unit_name}",
        "-p",
        f"MemoryMax={memory_max_mb}M",
        "-p",
        "MemorySwapMax=0",
        "--",
        "qemu-system-x86_64",
        "-enable-kvm",
        "-cpu",
        "host",
        "-name",
        unit_name,
        "-machine",
        "q35",
        "-smp",
        str(vcpus),
        "-m",
        str(ram_mb),
        "-device",
        gpu_device,
        "-display",
        display_arg,
        "-drive",
        f"file={overlay_path},format=qcow2,if=virtio",
        "-netdev",
        "user,id=net0,restrict=on",
        "-device",
        "virtio-net-pci,netdev=net0",
        "-serial",
        f"file:{serial_log}",
        "-qmp",
        f"unix:{qmp_sock},server,nowait",
        "-usb",
        "-device",
        "qemu-xhci",
        "-device",
        "usb-tablet",
        "-device",
        "usb-kbd",
    ]
    if vars_path is not None:
        argv.extend(
            [
                "-drive",
                f"if=pflash,format=raw,readonly=on,file={ovmf_code_path}",
                "-drive",
                f"if=pflash,format=raw,file={vars_path}",
            ]
        )
    return argv


def build_benchmark_plan(
    *,
    host: HostCapabilities,
    qcow2_path: Path,
    max_slots: int = DEFAULT_MAX_SLOTS,
    ram_mb: int = DEFAULT_RAM_MB,
    vcpus: int = DEFAULT_VCPUS,
    host_reserve_fraction: float = DEFAULT_HOST_RESERVE_FRACTION,
    ovmf_code_path: Path = DEFAULT_OVMF_CODE_PATH,
    ovmf_vars_path: Path = DEFAULT_OVMF_VARS_PATH,
    work_dir: Path | None = None,
) -> dict[str, Any]:
    """Build a non-destructive dry-run capacity benchmark plan without launching VMs."""
    headroom = compute_headroom(
        host,
        max_slots=max_slots,
        ram_mb=ram_mb,
        vcpus=vcpus,
        host_reserve_fraction=host_reserve_fraction,
    )
    base_work_dir = work_dir or (Path(tempfile.gettempdir()) / "hornero-slot-bench")
    use_ovmf = ovmf_code_path.is_file() and ovmf_vars_path.is_file()

    def _slot_entry(slot_index: int) -> dict[str, Any]:
        slot_dir = base_work_dir / f"slot-{slot_index}"
        overlay_path = slot_dir / "disk.qcow2"
        vars_path = (slot_dir / "OVMF_VARS.4m.fd") if use_ovmf else None
        cmd = build_slot_systemd_command(
            slot_index=slot_index,
            overlay_path=overlay_path,
            qmp_sock=slot_dir / "qmp.sock",
            serial_log=slot_dir / "serial.log",
            ram_mb=ram_mb,
            vcpus=vcpus,
            virgl_available=host.virgl_available,
            ovmf_code_path=ovmf_code_path,
            vars_path=vars_path,
        )
        return {
            "slot_index": slot_index,
            "unit_name": f"hornero-bench-slot-{slot_index}",
            "overlay_path": str(overlay_path),
            "memory_max_mb": headroom.per_slot_cgroup_mb,
            "command": cmd,
            "status": "planned",
            "boot_seconds": None,
            "rss_mib": None,
        }

    slots = [_slot_entry(idx) for idx in range(1, headroom.planned_slots + 1)]
    example_cmd = _slot_entry(1)["command"]

    return {
        "schema_version": SCHEMA_VERSION,
        "mode": "dry-run",
        "executed": False,
        "locally_benchmarked_slots": None,
        "qcow2_path": str(qcow2_path),
        "qcow2_exists": qcow2_path.is_file(),
        "slot_profile": {
            "ram_mb": ram_mb,
            "cgroup_headroom_mb": VIRGL_CGROUP_HEADROOM_MB,
            "per_slot_cgroup_mb": headroom.per_slot_cgroup_mb,
            "vcpus": vcpus,
            "requested_max_slots": max_slots,
            "host_reserve_fraction": host_reserve_fraction,
            "threads_per_slot": headroom.threads_per_slot,
            "render_mode": "virgl" if host.virgl_available else "llvmpipe",
        },
        "host_capabilities": host.to_dict(),
        "headroom": headroom.to_dict(),
        "systemd_run_example": example_cmd,
        "bare_metal_execution": {
            "summary": (
                "Run on a dedicated bare-metal Linux host with /dev/kvm, qemu-system-x86_64, "
                "qemu-img, and systemd user scopes. Each slot runs inside an isolated "
                "systemd-run --user --scope with MemoryMax=<ram+1200>M and MemorySwapMax=0."
            ),
            "command_example": (
                f"python3 tools/benchmark_slots.py --qcow2 {qcow2_path} "
                f"--max-slots {max_slots} --ram-mb {ram_mb} --vcpus {vcpus} "
                "--output-json slot-benchmark-report.json"
            ),
        },
        "slots": slots,
    }


def _read_process_rss_mib(pid: int) -> float | None:
    status_path = Path(f"/proc/{pid}/status")
    if not status_path.is_file():
        return None
    for line in status_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        if line.startswith("VmRSS:"):
            parts = line.split()
            if len(parts) >= 2:
                with contextlib.suppress(ValueError):
                    return round(int(parts[1]) / 1024.0, 2)
    return None


def _stop_slot_process(proc: subprocess.Popen[bytes], unit_name: str) -> None:
    with contextlib.suppress(OSError):
        proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            proc.kill()
            proc.wait(timeout=3)
    if shutil.which("systemctl") is not None:
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                ["systemctl", "--user", "stop", f"{unit_name}.scope"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )


def run_live_benchmark(
    *,
    host: HostCapabilities,
    qcow2_path: Path,
    max_slots: int = DEFAULT_MAX_SLOTS,
    ram_mb: int = DEFAULT_RAM_MB,
    vcpus: int = DEFAULT_VCPUS,
    host_reserve_fraction: float = DEFAULT_HOST_RESERVE_FRACTION,
    settle_seconds: float = DEFAULT_SETTLE_SECONDS,
    ovmf_code_path: Path = DEFAULT_OVMF_CODE_PATH,
    ovmf_vars_path: Path = DEFAULT_OVMF_VARS_PATH,
) -> dict[str, Any]:
    """Execute staggered concurrent KVM slots under systemd-run and measure verified capacity."""
    if settle_seconds < 1.0:
        raise ValueError("settle_seconds must be >= 1.0")
    if not qcow2_path.is_file():
        raise FileNotFoundError(f"Base QCOW2 image not found: {qcow2_path}")

    plan = build_benchmark_plan(
        host=host,
        qcow2_path=qcow2_path,
        max_slots=max_slots,
        ram_mb=ram_mb,
        vcpus=vcpus,
        host_reserve_fraction=host_reserve_fraction,
        ovmf_code_path=ovmf_code_path,
        ovmf_vars_path=ovmf_vars_path,
    )
    headroom = plan["headroom"]
    if not headroom["eligible_for_live_run"]:
        reasons = "; ".join(headroom["gate_reasons"]) or "Host ineligible for live KVM benchmark"
        raise RuntimeError(f"Refusing live benchmark: {reasons}")

    use_ovmf = ovmf_code_path.is_file() and ovmf_vars_path.is_file()
    processes: list[tuple[subprocess.Popen[bytes], str]] = []
    slot_results: list[dict[str, Any]] = []
    verified_slots = 0

    with tempfile.TemporaryDirectory(prefix="hornero-slot-bench-") as tmp_root:
        root_dir = Path(tmp_root)
        try:
            for idx in range(1, headroom["planned_slots"] + 1):
                slot_dir = root_dir / f"slot-{idx}"
                slot_dir.mkdir(parents=True, exist_ok=True)
                overlay_path = slot_dir / "disk.qcow2"
                qmp_sock = slot_dir / "qmp.sock"
                serial_log = slot_dir / "serial.log"
                vars_path: Path | None = None

                subprocess.run(
                    [
                        "qemu-img",
                        "create",
                        "-q",
                        "-f",
                        "qcow2",
                        "-F",
                        "qcow2",
                        "-b",
                        str(qcow2_path),
                        str(overlay_path),
                    ],
                    check=True,
                )
                if use_ovmf:
                    vars_path = slot_dir / "OVMF_VARS.4m.fd"
                    shutil.copyfile(ovmf_vars_path, vars_path)

                unit_name = f"hornero-bench-slot-{idx}"
                cmd = build_slot_systemd_command(
                    slot_index=idx,
                    overlay_path=overlay_path,
                    qmp_sock=qmp_sock,
                    serial_log=serial_log,
                    ram_mb=ram_mb,
                    vcpus=vcpus,
                    virgl_available=host.virgl_available,
                    ovmf_code_path=ovmf_code_path,
                    vars_path=vars_path,
                )
                t0 = time.monotonic()
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                processes.append((proc, unit_name))
                time.sleep(settle_seconds)
                elapsed = round(time.monotonic() - t0, 2)

                all_alive = all(p.poll() is None for p, _ in processes)
                rss_mib = _read_process_rss_mib(proc.pid)
                slot_results.append(
                    {
                        "slot_index": idx,
                        "unit_name": unit_name,
                        "overlay_path": str(overlay_path),
                        "memory_max_mb": headroom["per_slot_cgroup_mb"],
                        "command": cmd,
                        "status": "passed" if all_alive else "failed",
                        "boot_seconds": elapsed,
                        "rss_mib": rss_mib,
                    }
                )
                if not all_alive:
                    break
                verified_slots = idx
        finally:
            for proc, unit_name in reversed(processes):
                _stop_slot_process(proc, unit_name)

    plan["mode"] = "live"
    plan["executed"] = True
    plan["locally_benchmarked_slots"] = verified_slots
    plan["slots"] = slot_results
    return plan


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for the slot capacity benchmarker."""
    parser = argparse.ArgumentParser(
        description=(
            "HorneroOS Playground multi-slot KVM capacity benchmarker "
            "(dry-run plan or bare-metal systemd-run execution)"
        ),
        epilog=(
            "Bare-metal systemd-run example:\n"
            "  python3 tools/benchmark_slots.py --qcow2 /var/lib/hornero/horneroos.qcow2 "
            "--max-slots 6 --ram-mb 4096 --vcpus 2 --output-json bench.json"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Compute host headroom and emit JSON plan without launching VMs",
    )
    parser.add_argument(
        "--qcow2",
        type=Path,
        default=DEFAULT_QCOW2_PATH,
        help=f"Base HorneroOS QCOW2 image path (default: {DEFAULT_QCOW2_PATH})",
    )
    parser.add_argument(
        "--max-slots",
        type=int,
        default=DEFAULT_MAX_SLOTS,
        help=f"Maximum concurrent slots to plan or benchmark (default: {DEFAULT_MAX_SLOTS})",
    )
    parser.add_argument(
        "--ram-mb",
        type=int,
        default=DEFAULT_RAM_MB,
        help=f"Guest RAM per slot in MiB (default: {DEFAULT_RAM_MB})",
    )
    parser.add_argument(
        "--vcpus",
        type=int,
        default=DEFAULT_VCPUS,
        help=f"Guest vCPUs per slot (default: {DEFAULT_VCPUS})",
    )
    parser.add_argument(
        "--host-reserve-fraction",
        type=float,
        default=DEFAULT_HOST_RESERVE_FRACTION,
        help=f"Fraction of host RAM/CPU reserved for host OS & VirGL (default: "
        f"{DEFAULT_HOST_RESERVE_FRACTION})",
    )
    parser.add_argument(
        "--settle-seconds",
        type=float,
        default=DEFAULT_SETTLE_SECONDS,
        help=f"Seconds to wait per slot in live mode before sampling (default: "
        f"{DEFAULT_SETTLE_SECONDS})",
    )
    parser.add_argument(
        "--ovmf-code",
        type=Path,
        default=DEFAULT_OVMF_CODE_PATH,
        help=f"OVMF_CODE.4m.fd path (default: {DEFAULT_OVMF_CODE_PATH})",
    )
    parser.add_argument(
        "--ovmf-vars",
        type=Path,
        default=DEFAULT_OVMF_VARS_PATH,
        help=f"OVMF_VARS.4m.fd template path (default: {DEFAULT_OVMF_VARS_PATH})",
    )
    parser.add_argument(
        "--output-json",
        type=Path,
        default=None,
        help="Optional path to write the JSON report to",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for HorneroOS slot capacity benchmarking."""
    args = parse_args(argv)
    host = probe_host_capabilities()

    try:
        if args.dry_run:
            report = build_benchmark_plan(
                host=host,
                qcow2_path=args.qcow2,
                max_slots=args.max_slots,
                ram_mb=args.ram_mb,
                vcpus=args.vcpus,
                host_reserve_fraction=args.host_reserve_fraction,
                ovmf_code_path=args.ovmf_code,
                ovmf_vars_path=args.ovmf_vars,
            )
        else:
            report = run_live_benchmark(
                host=host,
                qcow2_path=args.qcow2,
                max_slots=args.max_slots,
                ram_mb=args.ram_mb,
                vcpus=args.vcpus,
                host_reserve_fraction=args.host_reserve_fraction,
                settle_seconds=args.settle_seconds,
                ovmf_code_path=args.ovmf_code,
                ovmf_vars_path=args.ovmf_vars,
            )
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    serialized = json.dumps(report, indent=2) + "\n"
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(serialized, encoding="utf-8")
    print(serialized, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
