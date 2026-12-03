#!/usr/bin/env python3
"""Reproducible workstation, scheduler, slice, and CLI benchmark harness for HorneroOS.

Measures real host workstation behavior under ``systemd-run --user --scope`` resource
caps without mutating bootloaders, kernels, pacman configuration, or Secure Boot/TPM
state. External/unbooted kernels and unconfigured SCX daemons are explicitly marked
``not_measured_on_metal`` with ``GATE-HOST-BOOT`` rather than fabricating numbers.

Example usage:
    python3 tools/benchmark_workstation.py --dry-run

    systemd-run --user --scope -p CPUQuota=800% -p MemoryHigh=3G -p MemoryMax=4G \\
      -p MemorySwapMax=1G -- python3 tools/benchmark_workstation.py \\
      --samples 15 --cli-samples 7 \\
      --output-json distributions/benchmarks/colibri-baseline.json \\
      --output-md distributions/benchmarks/colibri-baseline.md
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import platform
import shutil
import socket
import statistics
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "hornero-workstation-benchmark/v1"
REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PROFILES_PATH = REPO_ROOT / "profiles/performance-profiles.json"

DEFAULT_WAKEUP_SAMPLES = 20
DEFAULT_CLI_SAMPLES = 7
DEFAULT_SLEEP_TARGET_MS = 10.0
DEFAULT_WORKER_CPU_QUOTA = "400%"
DEFAULT_WORKER_MEM_HIGH = "512M"
DEFAULT_WORKER_MEM_MAX = "768M"
DEFAULT_WORKER_CPU_WEIGHT = 50
DEFAULT_WORKER_IO_WEIGHT = 50

CONFLICTING_SCHEDULER_SERVICES = (
    "scx.service",
    "ananicy-cpp.service",
    "auto-cpufreq.service",
    "tuned.service",
)
TRACKED_USER_SLICES = (
    "app-agents.slice",
    "app-models.slice",
    "app-studio.slice",
    "app-games.slice",
)


@dataclass(frozen=True, slots=True)
class LatencySummary:
    """Statistical summary over real measured millisecond samples."""

    n: int
    unit: str
    min_ms: float
    median_ms: float
    p95_ms: float
    max_ms: float
    mean_ms: float
    stddev_ms: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class WorkstationSnapshot:
    """Observed host hardware, kernel, scheduler, and slice capabilities."""

    hostname: str
    kernel_release: str
    os_pretty_name: str
    cpu_model: str
    cpu_cores: int
    cpu_isa_tiers: tuple[str, ...]
    mem_total_mib: int
    mem_available_mib: int
    swap_total_mib: int
    swap_free_mib: int
    gpu_devices: tuple[str, ...]
    sched_ext_supported: bool
    sched_ext_state: str
    effective_scheduler: str
    scx_tools_available: dict[str, bool]
    systemd_run_available: bool
    horneroctl_path: str | None
    qs_path: str | None
    hyprctl_path: str | None
    user_slices_present: dict[str, bool]
    conflicting_services_active: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["cpu_isa_tiers"] = list(self.cpu_isa_tiers)
        payload["gpu_devices"] = list(self.gpu_devices)
        payload["conflicting_services_active"] = list(self.conflicting_services_active)
        return payload


def summarize_samples(samples_ms: list[float]) -> LatencySummary:
    """Compute exact min, median, p95, max, mean, and sample stddev for non-empty samples."""
    if not samples_ms:
        raise ValueError("samples_ms must not be empty")
    ordered = sorted(float(x) for x in samples_ms)
    n = len(ordered)
    if n == 1:
        p95 = ordered[0]
        stddev = 0.0
    else:
        rank = 0.95 * (n - 1)
        lo = math.floor(rank)
        hi = math.ceil(rank)
        frac = rank - lo
        p95 = ordered[lo] + (ordered[hi] - ordered[lo]) * frac
        stddev = statistics.stdev(ordered)

    return LatencySummary(
        n=n,
        unit="ms",
        min_ms=round(ordered[0], 3),
        median_ms=round(statistics.median(ordered), 3),
        p95_ms=round(p95, 3),
        max_ms=round(ordered[-1], 3),
        mean_ms=round(statistics.fmean(ordered), 3),
        stddev_ms=round(stddev, 3),
    )


def _read_meminfo(meminfo_path: Path = Path("/proc/meminfo")) -> dict[str, int]:
    values: dict[str, int] = {}
    if not meminfo_path.is_file():
        return values
    for line in meminfo_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        if ":" not in line:
            continue
        key, raw_val = line.split(":", 1)
        parts = raw_val.strip().split()
        if not parts:
            continue
        with contextlib.suppress(ValueError):
            values[key] = int(parts[0]) // 1024
    return values


def _read_cpu_model(cpuinfo_path: Path = Path("/proc/cpuinfo")) -> str:
    if not cpuinfo_path.is_file():
        return platform.processor() or "unknown"
    for line in cpuinfo_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        if line.startswith("model name") and ":" in line:
            return line.split(":", 1)[1].strip()
    return platform.processor() or "unknown"


def _read_os_pretty_name(os_release_path: Path = Path("/etc/os-release")) -> str:
    if not os_release_path.is_file():
        return platform.system()
    for line in os_release_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        if line.startswith("PRETTY_NAME="):
            return line.split("=", 1)[1].strip().strip('"')
    return platform.system()


def _detect_cpu_isa_tiers(
    run_fn: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> tuple[str, ...]:
    ld_candidates = (
        Path("/lib64/ld-linux-x86-64.so.2"),
        Path("/usr/lib/ld-linux-x86-64.so.2"),
    )
    ld_path = next((p for p in ld_candidates if p.exists()), None)
    if ld_path is None:
        return ()
    try:
        res = run_fn(
            [str(ld_path), "--help"],
            capture_output=True,
            text=True,
            check=False,
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return ()

    tiers: list[str] = []
    for line in res.stdout.splitlines():
        stripped = line.strip()
        if stripped.startswith("x86-64-v") and "(supported" in stripped:
            tier = stripped.split()[0]
            if tier not in tiers:
                tiers.append(tier)
    return tuple(sorted(tiers))


def _detect_gpu_devices(drm_dir: Path = Path("/sys/class/drm")) -> tuple[str, ...]:
    if not drm_dir.is_dir():
        return ()
    devices: list[str] = []
    for entry in sorted(drm_dir.iterdir()):
        if not entry.name.startswith("card") or "-" in entry.name:
            continue
        vendor_file = entry / "device/vendor"
        vendor = (
            vendor_file.read_text(encoding="utf-8", errors="ignore").strip()
            if vendor_file.is_file()
            else "unknown"
        )
        vendor_name = {
            "0x10de": "NVIDIA",
            "0x1002": "AMD",
            "0x8086": "Intel",
            "0x1af4": "VirtIO",
        }.get(vendor.lower(), vendor)
        devices.append(f"{entry.name} ({vendor_name})")
    return tuple(devices)


def _probe_systemd_units(
    systemctl_path: str | None,
    run_fn: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> tuple[dict[str, bool], tuple[str, ...]]:
    slices = {name: False for name in TRACKED_USER_SLICES}
    conflicts: list[str] = []
    if systemctl_path is None:
        return slices, ()

    with contextlib.suppress(OSError, subprocess.SubprocessError):
        res = run_fn(
            [systemctl_path, "--user", "list-unit-files", "app-*.slice", "--no-legend"],
            capture_output=True,
            text=True,
            check=False,
            timeout=4,
        )
        present = {
            line.split()[0]
            for line in res.stdout.splitlines()
            if line.strip() and len(line.split()) >= 1
        }
        for name in TRACKED_USER_SLICES:
            slices[name] = name in present

    for svc in CONFLICTING_SCHEDULER_SERVICES:
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            res = run_fn(
                [systemctl_path, "is-active", svc],
                capture_output=True,
                text=True,
                check=False,
                timeout=3,
            )
            if res.stdout.strip() == "active":
                conflicts.append(svc)

    return slices, tuple(conflicts)


def probe_workstation_snapshot(
    *,
    horneroctl_override: Path | None = None,
    meminfo_path: Path = Path("/proc/meminfo"),
    cpuinfo_path: Path = Path("/proc/cpuinfo"),
    os_release_path: Path = Path("/etc/os-release"),
    sched_ext_dir: Path = Path("/sys/kernel/sched_ext"),
    drm_dir: Path = Path("/sys/class/drm"),
    which_fn: Callable[[str], str | None] = shutil.which,
    run_fn: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> WorkstationSnapshot:
    """Collect read-only host hardware, kernel, sched-ext, slice, and tool metadata."""
    mem = _read_meminfo(meminfo_path)
    sched_ext_supported = sched_ext_dir.is_dir()
    state_file = sched_ext_dir / "state"
    sched_ext_state = (
        state_file.read_text(encoding="utf-8", errors="ignore").strip()
        if state_file.is_file()
        else ("unknown" if sched_ext_supported else "unsupported")
    )
    ops_file = sched_ext_dir / "root/ops"
    active_ops = (
        ops_file.read_text(encoding="utf-8", errors="ignore").strip()
        if ops_file.is_file()
        else ""
    )
    effective_scheduler = (
        f"sched_ext:{active_ops}"
        if sched_ext_state == "enabled" and active_ops
        else ("sched_ext" if sched_ext_state == "enabled" else "eevdf (native)")
    )

    horneroctl_path = (
        str(horneroctl_override)
        if horneroctl_override is not None
        else which_fn("horneroctl")
    )
    systemctl_path = which_fn("systemctl")
    user_slices_present, conflicts = _probe_systemd_units(systemctl_path, run_fn=run_fn)

    return WorkstationSnapshot(
        hostname=socket.gethostname(),
        kernel_release=platform.release(),
        os_pretty_name=_read_os_pretty_name(os_release_path),
        cpu_model=_read_cpu_model(cpuinfo_path),
        cpu_cores=os.cpu_count() or 1,
        cpu_isa_tiers=_detect_cpu_isa_tiers(run_fn=run_fn),
        mem_total_mib=mem.get("MemTotal", 0),
        mem_available_mib=mem.get("MemAvailable", mem.get("MemFree", 0)),
        swap_total_mib=mem.get("SwapTotal", 0),
        swap_free_mib=mem.get("SwapFree", 0),
        gpu_devices=_detect_gpu_devices(drm_dir),
        sched_ext_supported=sched_ext_supported,
        sched_ext_state=sched_ext_state,
        effective_scheduler=effective_scheduler,
        scx_tools_available={
            "scxctl": which_fn("scxctl") is not None,
            "scx_loader": which_fn("scx_loader") is not None,
            "scx_bpfland": which_fn("scx_bpfland") is not None,
            "scx_lavd": which_fn("scx_lavd") is not None,
            "scx_rusty": which_fn("scx_rusty") is not None,
            "scx_flash": which_fn("scx_flash") is not None,
            "scx_cosmos": which_fn("scx_cosmos") is not None,
        },
        systemd_run_available=which_fn("systemd-run") is not None,
        horneroctl_path=horneroctl_path,
        qs_path=which_fn("qs"),
        hyprctl_path=which_fn("hyprctl"),
        user_slices_present=user_slices_present,
        conflicting_services_active=conflicts,
    )


def audit_workstation_sysctls(
    profiles_path: Path = DEFAULT_PROFILES_PATH,
    proc_sys_root: Path = Path("/proc/sys"),
) -> list[dict[str, Any]]:
    """Read live ``/proc/sys`` values for every documented workstation sysctl."""
    catalog = json.loads(profiles_path.read_text(encoding="utf-8"))
    results: list[dict[str, Any]] = []
    for item in catalog.get("workstation_sysctls", []):
        key = str(item["key"])
        rel_path = key.replace(".", "/")
        sys_file = proc_sys_root / rel_path
        observed: str | None = None
        if sys_file.is_file():
            with contextlib.suppress(OSError):
                observed = sys_file.read_text(encoding="utf-8", errors="ignore").strip()
        target = str(item["target"])
        results.append(
            {
                "key": key,
                "observed": observed,
                "target": target,
                "stock_default": str(item["stock_default"]),
                "matches_target": observed == target,
                "restore_command": str(item["restore_command"]),
                "rationale": str(item["rationale"]),
            }
        )
    return results


def build_agent_worker_systemd_command(
    *,
    unit_name: str = "hornero-bench-agent-load",
    cpu_quota: str = DEFAULT_WORKER_CPU_QUOTA,
    memory_high: str = DEFAULT_WORKER_MEM_HIGH,
    memory_max: str = DEFAULT_WORKER_MEM_MAX,
    cpu_weight: int = DEFAULT_WORKER_CPU_WEIGHT,
    io_weight: int = DEFAULT_WORKER_IO_WEIGHT,
    duration_seconds: float = 4.0,
) -> list[str]:
    """Build exact ``systemd-run --user --scope`` command for bounded mixed-load worker."""
    worker_py = (
        "import time; "
        f"end = time.monotonic() + {duration_seconds:.3f}; "
        "buf = bytearray(32 * 1024 * 1024); "
        "acc = 0\n"
        "while time.monotonic() < end:\n"
        "    for i in range(0, len(buf), 4096): buf[i] = (buf[i] + 1) & 0xff\n"
        "    acc += sum(x * x for x in range(250))\n"
    )
    return [
        "systemd-run",
        "--user",
        "--scope",
        "--quiet",
        f"--unit={unit_name}",
        "-p",
        f"CPUQuota={cpu_quota}",
        "-p",
        f"MemoryHigh={memory_high}",
        "-p",
        f"MemoryMax={memory_max}",
        "-p",
        "MemorySwapMax=0",
        "-p",
        f"CPUWeight={cpu_weight}",
        "-p",
        f"IOWeight={io_weight}",
        "--",
        sys.executable,
        "-c",
        worker_py,
    ]


def measure_timer_wakeup_jitter(
    *,
    samples: int = DEFAULT_WAKEUP_SAMPLES,
    target_sleep_ms: float = DEFAULT_SLEEP_TARGET_MS,
) -> dict[str, Any]:
    """Measure interactive timer wake-up overshoot in milliseconds over ``samples`` runs."""
    if samples < 1:
        raise ValueError("samples must be >= 1")
    if target_sleep_ms <= 0:
        raise ValueError("target_sleep_ms must be > 0")

    target_s = target_sleep_ms / 1000.0
    overshoots_ms: list[float] = []
    for _ in range(samples):
        t0 = time.perf_counter_ns()
        time.sleep(target_s)
        elapsed_ms = (time.perf_counter_ns() - t0) / 1_000_000.0
        overshoots_ms.append(max(0.0, elapsed_ms - target_sleep_ms))

    summary = summarize_samples(overshoots_ms)
    return {
        "target_sleep_ms": target_sleep_ms,
        "summary": summary.to_dict(),
    }


def run_mixed_workload_responsiveness(
    *,
    snapshot: WorkstationSnapshot,
    samples: int = DEFAULT_WAKEUP_SAMPLES,
    target_sleep_ms: float = DEFAULT_SLEEP_TARGET_MS,
) -> dict[str, Any]:
    """Measure idle wakeup jitter vs bounded concurrent background worker load."""
    idle = measure_timer_wakeup_jitter(samples=samples, target_sleep_ms=target_sleep_ms)

    if not snapshot.systemd_run_available:
        return {
            "status": "gated_no_systemd_run",
            "scheduler": snapshot.effective_scheduler,
            "idle_wakeup_jitter": idle,
            "under_capped_load_wakeup_jitter": None,
            "worker_caps": None,
        }

    unit_name = f"hornero-bench-agent-load-{os.getpid()}"
    worker_duration = max(2.5, (samples * target_sleep_ms / 1000.0) + 1.5)
    worker_cmd = build_agent_worker_systemd_command(
        unit_name=unit_name,
        duration_seconds=worker_duration,
    )
    proc = subprocess.Popen(
        worker_cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        # Allow the bounded worker scope to enter steady-state memory/CPU allocation.
        time.sleep(0.2)
        under_load = measure_timer_wakeup_jitter(
            samples=samples,
            target_sleep_ms=target_sleep_ms,
        )
        worker_alive_during_probe = proc.poll() is None
    finally:
        if proc.poll() is None:
            with contextlib.suppress(OSError):
                proc.terminate()
            with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                proc.wait(timeout=3)
        if shutil.which("systemctl") is not None:
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                subprocess.run(
                    ["systemctl", "--user", "stop", f"{unit_name}.scope"],
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3,
                )

    idle_p95 = idle["summary"]["p95_ms"]
    load_p95 = under_load["summary"]["p95_ms"]
    return {
        "status": "measured",
        "scheduler": snapshot.effective_scheduler,
        "worker_alive_during_probe": worker_alive_during_probe,
        "worker_caps": {
            "unit_name": unit_name,
            "cpu_quota": DEFAULT_WORKER_CPU_QUOTA,
            "memory_high": DEFAULT_WORKER_MEM_HIGH,
            "memory_max": DEFAULT_WORKER_MEM_MAX,
            "memory_swap_max": "0",
            "cpu_weight": DEFAULT_WORKER_CPU_WEIGHT,
            "io_weight": DEFAULT_WORKER_IO_WEIGHT,
        },
        "idle_wakeup_jitter": idle,
        "under_capped_load_wakeup_jitter": under_load,
        "p95_delta_ms": round(load_p95 - idle_p95, 3),
    }


def _probe_command_latency(
    argv: list[str],
    *,
    samples: int,
    run_fn: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> dict[str, Any]:
    latencies_ms: list[float] = []
    exit_codes: list[int] = []
    json_ok = True
    for _ in range(samples):
        t0 = time.perf_counter_ns()
        try:
            res = run_fn(
                argv,
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
            elapsed_ms = (time.perf_counter_ns() - t0) / 1_000_000.0
            latencies_ms.append(elapsed_ms)
            exit_codes.append(res.returncode)
            if res.returncode != 0:
                json_ok = False
            elif "--json" in argv or "-j" in argv or ("debug" in argv and "dump" in argv):
                try:
                    json.loads(res.stdout)
                except json.JSONDecodeError:
                    json_ok = False
        except (OSError, subprocess.SubprocessError):
            latencies_ms.append((time.perf_counter_ns() - t0) / 1_000_000.0)
            exit_codes.append(-1)
            json_ok = False

    return {
        "command": " ".join(argv[1:]) if len(argv) > 1 else argv[0],
        "status": "measured" if all(c == 0 for c in exit_codes) else "failed",
        "json_valid": json_ok,
        "exit_codes": exit_codes,
        "summary": summarize_samples(latencies_ms).to_dict(),
    }


def measure_horneroctl_probes(
    *,
    horneroctl_path: str | None,
    samples: int = DEFAULT_CLI_SAMPLES,
    run_fn: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> dict[str, Any]:
    """Measure read-only ``horneroctl --json`` probe latency across available commands."""
    if horneroctl_path is None:
        return {"status": "unavailable", "binary": None, "probes": {}}

    base_cmds: dict[str, list[str]] = {
        "version": [horneroctl_path, "--json", "version"],
        "mode_status": [horneroctl_path, "--json", "mode", "status"],
        "gaming_doctor": [horneroctl_path, "--json", "gaming", "doctor"],
    }
    optional_cmds: dict[str, list[str]] = {
        "perf_status": [horneroctl_path, "--json", "perf", "status"],
        "security_status": [horneroctl_path, "--json", "security", "status"],
    }

    probes: dict[str, Any] = {}
    for name, argv in base_cmds.items():
        probes[name] = _probe_command_latency(argv, samples=samples, run_fn=run_fn)

    for name, argv in optional_cmds.items():
        probe_check = run_fn(
            argv,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        if probe_check.returncode == 0:
            probes[name] = _probe_command_latency(argv, samples=samples, run_fn=run_fn)
        else:
            probes[name] = {
                "command": " ".join(argv[1:]),
                "status": "unsupported_by_installed_cli",
                "json_valid": False,
                "exit_codes": [probe_check.returncode],
                "summary": None,
            }

    return {
        "status": "measured",
        "binary": Path(horneroctl_path).name,
        "probes": probes,
    }


def measure_compositor_shell_probes(
    *,
    snapshot: WorkstationSnapshot,
    samples: int = DEFAULT_CLI_SAMPLES,
    shell_qml_path: Path = Path("/etc/xdg/quickshell/hornero/shell.qml"),
    run_fn: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> dict[str, Any]:
    """Measure read-only Hyprland and QuickShell IPC latency when a live session exists."""
    wayland_active = bool(
        os.environ.get("WAYLAND_DISPLAY") or os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    )
    results: dict[str, Any] = {"wayland_session_detected": wayland_active, "probes": {}}

    if snapshot.hyprctl_path and wayland_active:
        results["probes"]["hyprctl_version"] = _probe_command_latency(
            [snapshot.hyprctl_path, "-j", "version"],
            samples=samples,
            run_fn=run_fn,
        )
    else:
        results["probes"]["hyprctl_version"] = {
            "status": "unavailable_headless" if not wayland_active else "unavailable",
            "summary": None,
        }

    if snapshot.qs_path and shell_qml_path.is_file() and wayland_active:
        results["probes"]["quickshell_debug_dump"] = _probe_command_latency(
            [snapshot.qs_path, "-p", str(shell_qml_path), "ipc", "call", "debug", "dump"],
            samples=samples,
            run_fn=run_fn,
        )
    else:
        results["probes"]["quickshell_debug_dump"] = {
            "status": "unavailable_headless" if not wayland_active else "unavailable",
            "summary": None,
        }

    return results


def build_unbooted_kernel_gates(snapshot: WorkstationSnapshot) -> list[dict[str, Any]]:
    """Return explicit non-fabricated gates for kernels/schedulers not active on metal."""
    scx_ready = snapshot.sched_ext_supported and snapshot.scx_tools_available.get("scxctl", False)
    return [
        {
            "target_id": "linux-cachyos",
            "provider": "cachyos",
            "measurement_status": "not_measured_on_metal",
            "gate": "GATE-HOST-BOOT",
            "reason": (
                "CachyOS BORE kernel not installed/booted on host; kernel/pacman changes "
                "require explicit user authorization."
            ),
            "restore_command": "horneroctl kernel switch linux --yes",
        },
        {
            "target_id": "linux-cachyos-eac",
            "provider": "cachyos",
            "measurement_status": "not_measured_on_metal",
            "gate": "GATE-HOST-BOOT",
            "reason": (
                "Upstream CachyOS EAC Linux v2 signed kernel + Secure Boot path not booted "
                "on host; gated behind GATE-HOST-BOOT and GATE-HOST-SB-TPM."
            ),
            "restore_command": "horneroctl kernel switch linux --yes",
        },
        {
            "target_id": "scx_loader_profiles",
            "provider": "sched-ext/scx",
            "measurement_status": (
                "ready_unswitched" if scx_ready else "not_measured_on_metal"
            ),
            "gate": "GATE-HOST-BOOT" if not scx_ready else "GATE-SCX-RUNTIME",
            "reason": (
                "scxctl/scx_loader packages are not installed on host (requires Level 2 repo "
                "or scx-scheds/scx-tools install)."
                if not scx_ready
                else "scxctl available; live profile sweep can be executed without reboot."
            ),
            "restore_command": "horneroctl perf scheduler disable --yes",
        },
    ]


def build_dry_run_plan(
    *,
    snapshot: WorkstationSnapshot,
    profiles_path: Path = DEFAULT_PROFILES_PATH,
    samples: int = DEFAULT_WAKEUP_SAMPLES,
    cli_samples: int = DEFAULT_CLI_SAMPLES,
) -> dict[str, Any]:
    """Emit a non-destructive workstation benchmark plan without executing load probes."""
    return {
        "schema_version": SCHEMA_VERSION,
        "mode": "dry-run",
        "executed": False,
        "generated_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "host": snapshot.to_dict(),
        "plan": {
            "wakeup_samples": samples,
            "cli_samples": cli_samples,
            "sleep_target_ms": DEFAULT_SLEEP_TARGET_MS,
            "worker_systemd_command": build_agent_worker_systemd_command(
                unit_name="hornero-bench-agent-load-dryrun"
            ),
            "restore_commands": {
                "scheduler_eevdf": "sudo systemctl disable --now scx_loader.service scx.service",
                "workstation_sysctl_mask": (
                    "sudo touch /etc/sysctl.d/99-hornero-workstation.conf && sudo sysctl --system"
                ),
            },
        },
        "sysctl_audit": audit_workstation_sysctls(profiles_path=profiles_path),
        "unbooted_kernel_gates": build_unbooted_kernel_gates(snapshot),
        "benchmarks": None,
    }


def run_workstation_benchmark(
    *,
    snapshot: WorkstationSnapshot,
    profiles_path: Path = DEFAULT_PROFILES_PATH,
    samples: int = DEFAULT_WAKEUP_SAMPLES,
    cli_samples: int = DEFAULT_CLI_SAMPLES,
) -> dict[str, Any]:
    """Execute live read-only workstation benchmarks and return structured evidence."""
    return {
        "schema_version": SCHEMA_VERSION,
        "mode": "live",
        "executed": True,
        "generated_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "host": snapshot.to_dict(),
        "sysctl_audit": audit_workstation_sysctls(profiles_path=profiles_path),
        "unbooted_kernel_gates": build_unbooted_kernel_gates(snapshot),
        "benchmarks": {
            "mixed_workload_responsiveness": run_mixed_workload_responsiveness(
                snapshot=snapshot,
                samples=samples,
            ),
            "horneroctl_cli_latency": measure_horneroctl_probes(
                horneroctl_path=snapshot.horneroctl_path,
                samples=cli_samples,
            ),
            "compositor_shell_readiness": measure_compositor_shell_probes(
                snapshot=snapshot,
                samples=cli_samples,
            ),
        },
        "restore_commands": {
            "scheduler_eevdf": "sudo systemctl disable --now scx_loader.service scx.service",
            "horneroctl_scheduler_disable": "horneroctl perf scheduler disable --yes",
            "workstation_sysctl_mask": (
                "sudo touch /etc/sysctl.d/99-hornero-workstation.conf && sudo sysctl --system"
            ),
        },
    }


def render_markdown_report(report: dict[str, Any]) -> str:
    """Render a truthful Markdown evidence report from a benchmark JSON payload."""
    host = report["host"]
    lines = [
        "# HorneroOS Workstation Baseline Benchmark Report",
        "",
        f"- **Schema:** `{report['schema_version']}`",
        f"- **Mode / Executed:** `{report['mode']}` (`executed={report['executed']}`)",
        f"- **Timestamp (UTC):** `{report['generated_at_utc']}`",
        f"- **Host:** `{host['hostname']}` — `{host['os_pretty_name']}`",
        f"- **Kernel:** `{host['kernel_release']}` "
        f"(`sched_ext_supported={host['sched_ext_supported']}`, "
        f"`sched_ext_state={host['sched_ext_state']}`, "
        f"`effective_scheduler={host['effective_scheduler']}`)",
        f"- **CPU:** `{host['cpu_model']}` ({host['cpu_cores']} logical CPUs, ISA tiers: "
        f"`{', '.join(host['cpu_isa_tiers']) or 'none'}`)",
        f"- **Memory:** `{host['mem_total_mib']} MiB` total / "
        f"`{host['mem_available_mib']} MiB` available "
        f"(Swap: `{host['swap_total_mib']} MiB` total)",
        f"- **GPU(s):** `{', '.join(host['gpu_devices']) or 'none detected'}`",
        "- **Scheduler exclusivity conflicts:** "
        f"`{', '.join(host['conflicting_services_active']) or 'none'}`",
        "",
        "## Workstation Sysctl Baseline & Restore Commands",
        "",
        "| Sysctl Key | Observed | Target | Default | Matches | Restore Command |",
        "|---|---|---|---|---|---|",
    ]
    for item in report.get("sysctl_audit", []):
        obs = item["observed"] if item["observed"] is not None else "unavailable"
        lines.append(
            f"| `{item['key']}` | `{obs}` | `{item['target']}` | `{item['stock_default']}` | "
            f"`{item['matches_target']}` | `{item['restore_command']}` |"
        )

    benchmarks = report.get("benchmarks")
    if benchmarks:
        mw = benchmarks["mixed_workload_responsiveness"]
        idle_s = mw["idle_wakeup_jitter"]["summary"]
        load_s = (
            mw["under_capped_load_wakeup_jitter"]["summary"]
            if mw.get("under_capped_load_wakeup_jitter")
            else None
        )
        lines.extend(
            [
                "",
                "## Mixed-Workload Wakeup Responsiveness (10 ms Timer Overshoot)",
                "",
                "| Phase | n | Median (ms) | p95 (ms) | Min (ms) | Max (ms) | Stddev (ms) |",
                "|---|---|---|---|---|---|---|",
                f"| Idle (`{mw['scheduler']}`) | {idle_s['n']} | {idle_s['median_ms']} | "
                f"{idle_s['p95_ms']} | {idle_s['min_ms']} | {idle_s['max_ms']} | "
                f"{idle_s['stddev_ms']} |",
            ]
        )
        if load_s is not None:
            lines.append(
                f"| Bounded Load (`CPUQuota={DEFAULT_WORKER_CPU_QUOTA}`, "
                f"`CPUWeight={DEFAULT_WORKER_CPU_WEIGHT}`) | "
                f"{load_s['n']} | {load_s['median_ms']} | {load_s['p95_ms']} | "
                f"{load_s['min_ms']} | {load_s['max_ms']} | {load_s['stddev_ms']} |"
            )

        cli = benchmarks["horneroctl_cli_latency"]
        if cli.get("probes"):
            lines.extend(
                [
                    "",
                    f"## `horneroctl` Read-Only CLI Latency (`{cli.get('binary')}`)",
                    "",
                    "| Probe | Status | n | Median (ms) | p95 (ms) | Stddev (ms) |",
                    "|---|---|---|---|---|---|",
                ]
            )
            for name, probe in cli["probes"].items():
                s = probe.get("summary")
                if s is None:
                    lines.append(f"| `{name}` | `{probe['status']}` | 0 | N/A | N/A | N/A |")
                else:
                    lines.append(
                        f"| `{name}` | `{probe['status']}` | {s['n']} | {s['median_ms']} | "
                        f"{s['p95_ms']} | {s['stddev_ms']} |"
                    )

        comp = benchmarks["compositor_shell_readiness"]
        if comp.get("probes"):
            lines.extend(
                [
                    "",
                    "## Compositor & QuickShell IPC Probes",
                    "",
                    "| Probe | Status | n | Median (ms) | p95 (ms) | Stddev (ms) |",
                    "|---|---|---|---|---|---|",
                ]
            )
            for name, probe in comp["probes"].items():
                s = probe.get("summary")
                if s is None:
                    lines.append(f"| `{name}` | `{probe['status']}` | 0 | N/A | N/A | N/A |")
                else:
                    lines.append(
                        f"| `{name}` | `{probe['status']}` | {s['n']} | {s['median_ms']} | "
                        f"{s['p95_ms']} | {s['stddev_ms']} |"
                    )

    lines.extend(
        [
            "",
            "## Unbooted Kernel / Scheduler Gates (Zero Fabricated Numbers)",
            "",
            "| Target | Provider | Measurement Status | Gate | Restore Command |",
            "|---|---|---|---|---|",
        ]
    )
    for gate in report.get("unbooted_kernel_gates", []):
        lines.append(
            f"| `{gate['target_id']}` | `{gate['provider']}` | `{gate['measurement_status']}` | "
            f"`{gate['gate']}` | `{gate['restore_command']}` |"
        )
    return "\n".join(lines) + "\n"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for the workstation benchmark harness."""
    parser = argparse.ArgumentParser(
        description="HorneroOS reproducible workstation & scheduler benchmark harness"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Collect host/sysctl snapshot and emit execution plan without running load probes",
    )
    parser.add_argument(
        "--samples",
        type=int,
        default=DEFAULT_WAKEUP_SAMPLES,
        help=f"Wakeup latency samples per phase (default: {DEFAULT_WAKEUP_SAMPLES})",
    )
    parser.add_argument(
        "--cli-samples",
        type=int,
        default=DEFAULT_CLI_SAMPLES,
        help=f"CLI/IPC probe samples per command (default: {DEFAULT_CLI_SAMPLES})",
    )
    parser.add_argument(
        "--profiles-json",
        type=Path,
        default=DEFAULT_PROFILES_PATH,
        help=f"Path to performance-profiles.json (default: {DEFAULT_PROFILES_PATH})",
    )
    parser.add_argument(
        "--horneroctl",
        type=Path,
        default=None,
        help="Optional explicit path to a horneroctl binary to benchmark",
    )
    parser.add_argument(
        "--output-json",
        type=Path,
        default=None,
        help="Optional path to write structured JSON benchmark report",
    )
    parser.add_argument(
        "--output-md",
        type=Path,
        default=None,
        help="Optional path to write Markdown benchmark report",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for workstation benchmark harness."""
    args = parse_args(argv)
    if args.samples < 1 or args.cli_samples < 1:
        print("error: --samples and --cli-samples must be >= 1", file=sys.stderr)
        return 2

    snapshot = probe_workstation_snapshot(horneroctl_override=args.horneroctl)
    if args.dry_run:
        report = build_dry_run_plan(
            snapshot=snapshot,
            profiles_path=args.profiles_json,
            samples=args.samples,
            cli_samples=args.cli_samples,
        )
    else:
        report = run_workstation_benchmark(
            snapshot=snapshot,
            profiles_path=args.profiles_json,
            samples=args.samples,
            cli_samples=args.cli_samples,
        )

    json_text = json.dumps(report, indent=2) + "\n"
    md_text = render_markdown_report(report)

    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json_text, encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(md_text, encoding="utf-8")

    print(json_text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
