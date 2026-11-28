#!/usr/bin/env python3
"""Reproducible conservative infrastructure & egress cost calculator for HorneroOS Playground."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from typing import Any

PER_SLOT_RAM_MIB = 4096 + 1200  # 4096 MiB guest + 1200 MiB host VirGL/QEMU headroom
PER_SLOT_VCPUS = 2
PER_SLOT_OVERLAY_GIB = 6.0
BASE_IMAGE_GIB = 12.0
CONTROL_PLANE_RAM_GIB = 2.0
CONTROL_PLANE_VCPUS = 2

# Conservative capacity derating constants (unbenchmarked pre-production model)
HOST_OVERHEAD_FRACTION = 0.20  # 20% host OS, orchestrator, ZFS/ext4 cache, and VirGL overhead
HOST_USABLE_RATIO = 1.0 - HOST_OVERHEAD_FRACTION
CPU_OVERSUBSCRIPTION_CEILING = 1.0  # Strictly <= 1.0x vCPU oversubscription for smooth UX
VIRGL_THREADS_PER_SLOT = 2.1  # 2.0 guest vCPUs + 0.1 host VirGL/WebRTC encode share
LLVMPIPE_THREADS_PER_SLOT = 4.0  # CPU software rasterization (llvmpipe) + Wayland + WebRTC encode
NESTED_KVM_EFFICIENCY = 0.85  # ~15% L1->L2 nested virtualization CPU/IO penalty
PRESENTER_BURST_RESERVE_PER_NODE = 1  # Reserved slot per node for startup bursts & Presenter Mode

PRODUCTION_VALIDATION_STATUS = "NOT YET VALIDATED — no cloud provider selected"


@dataclass(frozen=True, slots=True)
class WorkloadAssumptions:
    """Configurable workload parameters for sizing HorneroOS Playground capacity."""

    concurrent_sessions: int = 8
    session_duration_minutes: int = 20
    sessions_per_day: int = 120
    webrtc_bitrate_mbps: float = 6.0
    recording_hours_per_month: float = 10.0
    recording_bitrate_mbps: float = 18.0
    control_plane_overhead_usd: float = 0.0

    def __post_init__(self) -> None:
        if self.concurrent_sessions < 1:
            raise ValueError("concurrent_sessions must be >= 1")
        if self.session_duration_minutes < 1:
            raise ValueError("session_duration_minutes must be >= 1")
        if self.sessions_per_day < 0:
            raise ValueError("sessions_per_day must be >= 0")
        if self.webrtc_bitrate_mbps <= 0:
            raise ValueError("webrtc_bitrate_mbps must be > 0")


@dataclass(frozen=True, slots=True)
class BudgetTierEstimate:
    """Calculated viability, conservative capacity tiers, and cost breakdown for a hosting tier."""

    tier: str
    monthly_budget_usd: float
    hardware_spec: str
    viable: bool
    viability_label: str
    render_mode: str
    theoretical_max_slots: int
    estimated_conservative_slots: int
    estimated_virgl_slots: int | None
    estimated_software_render_slots: int
    locally_benchmarked_slots: int | None
    production_validated_slots: int
    production_validation_status: str
    max_concurrent_slots: int
    ram_gib: int
    vcpus: int
    gpu_virgl: str
    egress_included_tb: float
    estimated_egress_tb: float
    estimated_total_usd: float
    cost_per_slot_usd: float | None
    notes: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_resource_requirements(workload: WorkloadAssumptions) -> dict[str, Any]:
    """Compute baseline CPU, RAM, storage, egress, and recording footprint for a workload."""
    ram_gib = round(
        (workload.concurrent_sessions * PER_SLOT_RAM_MIB) / 1024.0 + CONTROL_PLANE_RAM_GIB,
        2,
    )
    vcpus = workload.concurrent_sessions * PER_SLOT_VCPUS + CONTROL_PLANE_VCPUS
    overlay_gib = round(workload.concurrent_sessions * PER_SLOT_OVERLAY_GIB + BASE_IMAGE_GIB, 2)

    monthly_stream_hours = (
        workload.sessions_per_day * 30.0 * (workload.session_duration_minutes / 60.0)
    )
    # 1 Mbps for 1 hour = 0.45 GB (0.00045 TB decimal); use decimal GB/TB.
    egress_gb = monthly_stream_hours * (workload.webrtc_bitrate_mbps * 3600.0 / 8.0 / 1000.0)
    egress_tb = round(egress_gb / 1000.0, 3)

    recording_gb = (
        workload.recording_hours_per_month
        * (workload.recording_bitrate_mbps * 3600.0 / 8.0 / 1000.0)
    )
    return {
        "concurrent_sessions": workload.concurrent_sessions,
        "ram_required_gib": ram_gib,
        "vcpus_required": vcpus,
        "ephemeral_storage_gib": overlay_gib,
        "recording_storage_gib": round(recording_gb, 2),
        "monthly_stream_hours": round(monthly_stream_hours, 2),
        "estimated_egress_tb": egress_tb,
        "per_slot_ram_mib": PER_SLOT_RAM_MIB,
        "per_slot_vcpus": PER_SLOT_VCPUS,
        "host_overhead_fraction": HOST_OVERHEAD_FRACTION,
        "cpu_oversubscription_ceiling": CPU_OVERSUBSCRIPTION_CEILING,
        "virgl_threads_per_slot": VIRGL_THREADS_PER_SLOT,
        "llvmpipe_threads_per_slot": LLVMPIPE_THREADS_PER_SLOT,
    }


def _compute_tier_capacities(
    *,
    ram_gib: int,
    vcpus: int,
    has_virgl: bool,
    nested_kvm: bool = False,
    nodes: int = 1,
) -> tuple[int, int | None, int, int]:
    """Return (theoretical_max, virgl_cons, llvmpipe_cons, effective_cons)."""
    if ram_gib <= 0 or vcpus <= 0:
        return (0, None, 0, 0)

    # 1. Theoretical maximum from raw RAM/CPU division (no overhead margin, no burst reserve).
    raw_usable_ram_gib = max(0.0, float(ram_gib) - CONTROL_PLANE_RAM_GIB * nodes)
    raw_by_ram = int((raw_usable_ram_gib * 1024.0) // PER_SLOT_RAM_MIB)
    raw_by_cpu = max(0, (vcpus - CONTROL_PLANE_VCPUS * nodes) // PER_SLOT_VCPUS)
    theoretical_max = min(raw_by_ram, raw_by_cpu)

    # 2. Conservative usable capacity after 20% host/orchestrator/VirGL overhead.
    cons_ram_gib = max(0.0, float(ram_gib) * HOST_USABLE_RATIO - CONTROL_PLANE_RAM_GIB * nodes)
    cons_by_ram = int((cons_ram_gib * 1024.0) // PER_SLOT_RAM_MIB)

    cons_vcpus = max(0.0, float(vcpus) * HOST_USABLE_RATIO - CONTROL_PLANE_VCPUS * nodes)
    cons_vcpus *= CPU_OVERSUBSCRIPTION_CEILING
    if nested_kvm:
        cons_vcpus *= NESTED_KVM_EFFICIENCY

    # Reserve 1 slot per node for startup bursts & Presenter isolation when node >= 5 raw slots.
    reserve = PRESENTER_BURST_RESERVE_PER_NODE * nodes if theoretical_max >= 5 * nodes else 0

    llvmpipe_raw = min(cons_by_ram, int(cons_vcpus // LLVMPIPE_THREADS_PER_SLOT))
    llvmpipe_reserve = reserve if llvmpipe_raw >= 4 else 0
    conservative_llvmpipe = max(0, llvmpipe_raw - llvmpipe_reserve)

    conservative_virgl: int | None = None
    if has_virgl:
        virgl_raw = min(cons_by_ram, int(cons_vcpus // VIRGL_THREADS_PER_SLOT))
        conservative_virgl = max(0, virgl_raw - reserve)
        conservative_effective = conservative_virgl
    else:
        conservative_effective = conservative_llvmpipe

    return (theoretical_max, conservative_virgl, conservative_llvmpipe, conservative_effective)


def evaluate_budget_tiers(workload: WorkloadAssumptions) -> list[BudgetTierEstimate]:
    """Evaluate all 6 hosting budget tiers with conservative, unbenchmarked capacity markers."""
    req = compute_resource_requirements(workload)
    egress_tb = float(req["estimated_egress_tb"])
    overhead = float(workload.control_plane_overhead_usd)

    tier_specs: list[dict[str, Any]] = [
        {
            "tier": "Sponsored / Free",
            "budget": 0.0,
            "base_usd": 0.0,
            "spec": "No dedicated KVM node (local launchers + DistroSea only)",
            "ram_gib": 0,
            "vcpus": 0,
            "nodes": 0,
            "nested_kvm": False,
            "gpu": "None",
            "egress_tb": 0.0,
            "egress_overage_per_tb": 0.0,
            "notes": (
                "UNVIABLE for hosted x86_64 KVM browser streaming; zero-cost path uses "
                "local launchers/ and third-party DistroSea queue only."
            ),
        },
        {
            "tier": "~$25/mo",
            "budget": 25.0,
            "base_usd": 24.0,
            "spec": "Budget KVM VPS (4-6 vCPU, 16 GiB RAM, no hardware iGPU)",
            "ram_gib": 16,
            "vcpus": 6,
            "nodes": 1,
            "nested_kvm": False,
            "gpu": "Software SwiftShader/llvmpipe only",
            "egress_tb": 4.0,
            "egress_overage_per_tb": 1.20,
            "notes": (
                "UNVIABLE for smooth multi-user WebRTC Playground (0 smooth llvmpipe slots after "
                "overhead; at most 1 degraded low-FPS software session)."
            ),
        },
        {
            "tier": "~$50/mo",
            "budget": 50.0,
            "base_usd": 52.0,
            "spec": "Bare-Metal Single Node (AX42 8c/16t + Radeon iGPU, 64 GiB ECC, 2x512 GB NVMe)",
            "ram_gib": 64,
            "vcpus": 16,
            "nodes": 1,
            "nested_kvm": False,
            "gpu": "Host Radeon/Intel iGPU (VirGL)",
            "egress_tb": 20.0,
            "egress_overage_per_tb": 1.10,
            "notes": (
                "Conservative est. ~4-6 VirGL sessions on AX42 iGPU (only ~2-4 smooth sessions "
                "under CPU-only llvmpipe on 16-20 threads). Never promise 7-10 @ 60 FPS without "
                "real multi-VM benchmarks."
            ),
        },
        {
            "tier": "~$100/mo",
            "budget": 100.0,
            "base_usd": 99.0,
            "spec": "Bare-Metal Higher-Concurrency (12c/24t + iGPU, 128 GiB RAM, 2x1 TB NVMe)",
            "ram_gib": 128,
            "vcpus": 24,
            "nodes": 1,
            "nested_kvm": False,
            "gpu": "Host iGPU / Workstation GPU (VirGL)",
            "egress_tb": 20.0,
            "egress_overage_per_tb": 1.10,
            "notes": (
                "Conservative est. ~6-8 VirGL slots (+1 Presenter/burst reserve) or ~3-4 llvmpipe "
                "slots if GPU VirGL is unavailable; awaiting local multi-VM benchmark."
            ),
        },
        {
            "tier": "~$200/mo",
            "budget": 200.0,
            "base_usd": 198.0,
            "spec": "2x Bare-Metal Nodes + Dedicated TURN/Recording Storage",
            "ram_gib": 256,
            "vcpus": 48,
            "nodes": 2,
            "nested_kvm": False,
            "gpu": "Dual Host iGPU/GPU (VirGL)",
            "egress_tb": 40.0,
            "egress_overage_per_tb": 1.10,
            "notes": (
                "Conservative est. ~10-14 VirGL slots across 2 nodes (~6-8 under CPU-only "
                "llvmpipe) with Presenter/failover headroom; unbenchmarked."
            ),
        },
        {
            "tier": "On-demand",
            "budget": 567.0,
            "base_usd": 567.0,
            "spec": "Cloud Nested KVM Burst (GCP n2-standard-16: 16 vCPU, 64 GiB RAM, no GPU)",
            "ram_gib": 64,
            "vcpus": 16,
            "nodes": 1,
            "nested_kvm": True,
            "gpu": "Software llvmpipe + L1->L2 nested overhead",
            "egress_tb": 1.0,
            "egress_overage_per_tb": 85.0,
            "notes": (
                "UNVIABLE for 60 FPS multi-user demos (~2 smooth llvmpipe slots due to no GPU + "
                "nested KVM tax; $85/TB cloud egress makes 24/7 use ~10x costlier)."
            ),
        },
    ]

    results: list[BudgetTierEstimate] = []
    for item in tier_specs:
        has_virgl = "VirGL" in item["gpu"]
        theoretical_max, cons_virgl, cons_llvmpipe, cons_slots = _compute_tier_capacities(
            ram_gib=int(item["ram_gib"]),
            vcpus=int(item["vcpus"]),
            has_virgl=has_virgl,
            nested_kvm=bool(item["nested_kvm"]),
            nodes=int(item["nodes"]),
        )

        overage_tb = max(0.0, egress_tb - float(item["egress_tb"]))
        total_usd = round(
            float(item["base_usd"])
            + overage_tb * float(item["egress_overage_per_tb"])
            + overhead,
            2,
        )

        render_mode = "none" if item["ram_gib"] == 0 else ("virgl" if has_virgl else "llvmpipe")

        if item["budget"] == 0.0:
            viable = False
            label = "UNVIABLE"
        elif cons_slots < 4 or not has_virgl:
            viable = False
            if item["tier"] == "On-demand":
                label = f"UNVIABLE (Burst Only: {cons_slots} llvmpipe slots)"
            else:
                label = "UNVIABLE"
        elif cons_slots < workload.concurrent_sessions:
            viable = True
            target = workload.concurrent_sessions
            label = f"PARTIAL ({cons_slots}/{target} conservative; unbenchmarked)"
        else:
            viable = True
            label = "VIABLE (Conservative Est.; unbenchmarked)"

        per_slot = round(total_usd / cons_slots, 2) if cons_slots > 0 else None
        results.append(
            BudgetTierEstimate(
                tier=item["tier"],
                monthly_budget_usd=float(item["budget"]),
                hardware_spec=item["spec"],
                viable=viable,
                viability_label=label,
                render_mode=render_mode,
                theoretical_max_slots=theoretical_max,
                estimated_conservative_slots=cons_slots,
                estimated_virgl_slots=cons_virgl,
                estimated_software_render_slots=cons_llvmpipe,
                locally_benchmarked_slots=None,
                production_validated_slots=0,
                production_validation_status=PRODUCTION_VALIDATION_STATUS,
                max_concurrent_slots=cons_slots,
                ram_gib=int(item["ram_gib"]),
                vcpus=int(item["vcpus"]),
                gpu_virgl=item["gpu"],
                egress_included_tb=float(item["egress_tb"]),
                estimated_egress_tb=egress_tb,
                estimated_total_usd=total_usd,
                cost_per_slot_usd=per_slot,
                notes=item["notes"],
            )
        )
    return results


def render_markdown_report(workload: WorkloadAssumptions) -> str:
    """Render a reproducible, conservative Markdown cost comparison table."""
    req = compute_resource_requirements(workload)
    tiers = evaluate_budget_tiers(workload)
    lines = [
        "# HorneroOS Playground Conservative Cost & Capacity Report",
        "",
        f"- **Target concurrency:** {req['concurrent_sessions']} active sessions "
        f"({req['ram_required_gib']} GiB RAM, {req['vcpus_required']} vCPUs)",
        f"- **Conservative model assumptions:** {int(HOST_OVERHEAD_FRACTION * 100)}% host/VirGL "
        f"headroom, <= {CPU_OVERSUBSCRIPTION_CEILING:.1f}x CPU oversubscription, "
        f"{VIRGL_THREADS_PER_SLOT}t/slot (VirGL) vs {LLVMPIPE_THREADS_PER_SLOT}t/slot "
        f"(llvmpipe), plus {PRESENTER_BURST_RESERVE_PER_NODE} Presenter/burst slot per node",
        f"- **Production validation status:** `0` ({PRODUCTION_VALIDATION_STATUS})",
        "- **Local multi-VM benchmark:** `null` (pending real multi-VM KVM load testing)",
        f"- **Monthly stream volume:** {req['monthly_stream_hours']} hrs "
        f"({req['estimated_egress_tb']} TB egress @ {workload.webrtc_bitrate_mbps} Mbps)",
        f"- **Storage footprint:** {req['ephemeral_storage_gib']} GiB live overlays + "
        f"{req['recording_storage_gib']} GiB recordings/month",
        "",
        "| Budget Tier | Status | Theoretical Max | Conservative (VirGL / llvmpipe) | "
        "Local Benchmark | Prod Validated | Est. Monthly Cost | $/Conservative Slot | Notes |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for t in tiers:
        per_slot = f"${t.cost_per_slot_usd:.2f}" if t.cost_per_slot_usd is not None else "N/A"
        virgl_str = str(t.estimated_virgl_slots) if t.estimated_virgl_slots is not None else "N/A"
        cons_str = (
            f"{t.estimated_conservative_slots} "
            f"({virgl_str} / {t.estimated_software_render_slots})"
        )
        local_str = (
            str(t.locally_benchmarked_slots) if t.locally_benchmarked_slots is not None else "null"
        )
        lines.append(
            f"| {t.tier} | {t.viability_label} | {t.theoretical_max_slots} | "
            f"{cons_str} | {local_str} | {t.production_validated_slots} | "
            f"${t.estimated_total_usd:.2f} | {per_slot} | {t.notes} |"
        )
    return "\n".join(lines) + "\n"


def render_json_report(workload: WorkloadAssumptions) -> str:
    payload = {
        "assumptions": asdict(workload),
        "validation_summary": {
            "locally_benchmarked_slots": None,
            "production_validated_slots": 0,
            "production_validation_status": PRODUCTION_VALIDATION_STATUS,
        },
        "requirements": compute_resource_requirements(workload),
        "tiers": [t.to_dict() for t in evaluate_budget_tiers(workload)],
    }
    return json.dumps(payload, indent=2) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="HorneroOS Playground conservative cost & capacity model"
    )
    parser.add_argument("--concurrent-sessions", type=int, default=8)
    parser.add_argument("--session-minutes", type=int, default=20)
    parser.add_argument("--sessions-per-day", type=int, default=120)
    parser.add_argument("--bitrate-mbps", type=float, default=6.0)
    parser.add_argument("--recording-hours-month", type=float, default=10.0)
    parser.add_argument("--control-plane-usd", type=float, default=0.0)
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    args = parser.parse_args(argv)

    workload = WorkloadAssumptions(
        concurrent_sessions=args.concurrent_sessions,
        session_duration_minutes=args.session_minutes,
        sessions_per_day=args.sessions_per_day,
        webrtc_bitrate_mbps=args.bitrate_mbps,
        recording_hours_per_month=args.recording_hours_month,
        control_plane_overhead_usd=args.control_plane_usd,
    )
    if args.format == "json":
        print(render_json_report(workload), end="")
    else:
        print(render_markdown_report(workload), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
