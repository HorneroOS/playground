#!/usr/bin/env python3
"""Reproducible infrastructure & egress cost calculator for HorneroOS Playground."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from typing import Any

PER_SLOT_RAM_MIB = 4096 + 1200  # 4096 MiB guest + 1200 MiB host VirGL headroom
PER_SLOT_VCPUS = 2
PER_SLOT_OVERLAY_GIB = 6.0
BASE_IMAGE_GIB = 12.0
CONTROL_PLANE_RAM_GIB = 2.0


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
    """Calculated viability and cost breakdown for a single hosting tier."""

    tier: str
    monthly_budget_usd: float
    hardware_spec: str
    viable: bool
    viability_label: str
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
    """Compute exact CPU, RAM, storage, egress, and recording footprint for a workload."""
    ram_gib = round(
        (workload.concurrent_sessions * PER_SLOT_RAM_MIB) / 1024.0 + CONTROL_PLANE_RAM_GIB,
        2,
    )
    vcpus = workload.concurrent_sessions * PER_SLOT_VCPUS + 2
    overlay_gib = round(workload.concurrent_sessions * PER_SLOT_OVERLAY_GIB + BASE_IMAGE_GIB, 2)

    monthly_stream_hours = (
        workload.sessions_per_day * 30.0 * (workload.session_duration_minutes / 60.0)
    )
    # 1 Mbps for 1 hour = 0.45 GB (0.00045 TB decimal / ~0.000419 TiB); use decimal GB/TB.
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
    }


def evaluate_budget_tiers(workload: WorkloadAssumptions) -> list[BudgetTierEstimate]:
    """Evaluate all 6 hosting budget tiers with honest viability markers."""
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
            "gpu": "Software SwiftShader/llvmpipe only",
            "egress_tb": 4.0,
            "egress_overage_per_tb": 1.20,
            "notes": (
                "UNVIABLE for 60 FPS multi-user Playground (at most 2 degraded software-rendered "
                "slots; misses VirGL and target concurrency)."
            ),
        },
        {
            "tier": "~$50/mo",
            "budget": 50.0,
            "base_usd": 52.0,
            "spec": "Bare-Metal Single Node (8c/16t Ryzen + iGPU, 64 GiB ECC, 2x512 GB NVMe)",
            "ram_gib": 64,
            "vcpus": 16,
            "gpu": "Host Radeon/Intel iGPU (VirGL)",
            "egress_tb": 20.0,
            "egress_overage_per_tb": 1.10,
            "notes": (
                "VIABLE baseline: supports 8-10 simultaneous 60 FPS VirGL sessions on one "
                "provider-independent bare-metal host."
            ),
        },
        {
            "tier": "~$100/mo",
            "budget": 100.0,
            "base_usd": 99.0,
            "spec": "Bare-Metal High-Concurrency (14c/20t or 12c/24t, 128 GiB RAM, 2x1 TB NVMe)",
            "ram_gib": 128,
            "vcpus": 24,
            "gpu": "Host iGPU / Workstation GPU (VirGL)",
            "egress_tb": 20.0,
            "egress_overage_per_tb": 1.10,
            "notes": (
                "VIABLE recommended: comfortably handles 12-16 public slots plus isolated "
                "Presenter Mode and Screenshot/Video Factory jobs."
            ),
        },
        {
            "tier": "~$200/mo",
            "budget": 200.0,
            "base_usd": 198.0,
            "spec": "2x Bare-Metal Nodes + Dedicated TURN/Recording Storage",
            "ram_gib": 256,
            "vcpus": 48,
            "gpu": "Dual Host iGPU/GPU (VirGL)",
            "egress_tb": 40.0,
            "egress_overage_per_tb": 1.10,
            "notes": (
                "VIABLE multi-node scale: supports 24-32 concurrent sessions with "
                "active/active failover and dedicated studio capacity."
            ),
        },
        {
            "tier": "On-demand",
            "budget": 567.0,
            "base_usd": 567.0,
            "spec": "Cloud Nested KVM Burst (e.g. 16 vCPU, 64 GiB RAM)",
            "ram_gib": 64,
            "vcpus": 16,
            "gpu": "Software/L2 nested overhead",
            "egress_tb": 1.0,
            "egress_overage_per_tb": 85.0,
            "notes": (
                "VIABLE for burst events only (~$0.31-$0.79/hr); cloud egress ($85/TB) and "
                "nested KVM tax make 24/7 operation ~10x costlier than bare-metal."
            ),
        },
    ]

    results: list[BudgetTierEstimate] = []
    for item in tier_specs:
        usable_ram_gib = max(0.0, float(item["ram_gib"]) - CONTROL_PLANE_RAM_GIB)
        max_by_ram = int((usable_ram_gib * 1024.0) // PER_SLOT_RAM_MIB)
        max_by_cpu = max(0, (int(item["vcpus"]) - 2) // PER_SLOT_VCPUS)
        max_slots = min(max_by_ram, max_by_cpu) if item["ram_gib"] > 0 else 0

        has_virgl = "VirGL" in item["gpu"]
        overage_tb = max(0.0, egress_tb - float(item["egress_tb"]))
        total_usd = round(
            float(item["base_usd"])
            + overage_tb * float(item["egress_overage_per_tb"])
            + overhead,
            2,
        )

        if item["budget"] == 0.0:
            viable = False
            label = "UNVIABLE"
        elif max_slots < 4 or not has_virgl:
            if item["tier"] == "On-demand":
                viable = max_slots >= 4
                label = "VIABLE (Burst Only)" if viable else "UNVIABLE"
            else:
                viable = False
                label = "UNVIABLE"
        elif max_slots < workload.concurrent_sessions:
            viable = True
            label = f"PARTIAL ({max_slots}/{workload.concurrent_sessions} slots)"
        else:
            viable = True
            label = "VIABLE"

        per_slot = round(total_usd / max_slots, 2) if max_slots > 0 else None
        results.append(
            BudgetTierEstimate(
                tier=item["tier"],
                monthly_budget_usd=float(item["budget"]),
                hardware_spec=item["spec"],
                viable=viable,
                viability_label=label,
                max_concurrent_slots=max_slots,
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
    """Render a reproducible Markdown cost comparison table."""
    req = compute_resource_requirements(workload)
    tiers = evaluate_budget_tiers(workload)
    lines = [
        "# HorneroOS Playground Cost & Capacity Report",
        "",
        f"- **Target concurrency:** {req['concurrent_sessions']} active sessions "
        f"({req['ram_required_gib']} GiB RAM, {req['vcpus_required']} vCPUs)",
        f"- **Monthly stream volume:** {req['monthly_stream_hours']} hrs "
        f"({req['estimated_egress_tb']} TB egress @ {workload.webrtc_bitrate_mbps} Mbps)",
        f"- **Storage footprint:** {req['ephemeral_storage_gib']} GiB live overlays + "
        f"{req['recording_storage_gib']} GiB recordings/month",
        "",
        "| Budget Tier | Status | Realistic Slots | Est. Monthly Cost | $/Slot | Notes |",
        "|---|---|---|---|---|---|",
    ]
    for t in tiers:
        per_slot = f"${t.cost_per_slot_usd:.2f}" if t.cost_per_slot_usd is not None else "N/A"
        lines.append(
            f"| {t.tier} | {t.viability_label} | {t.max_concurrent_slots} | "
            f"${t.estimated_total_usd:.2f} | {per_slot} | {t.notes} |"
        )
    return "\n".join(lines) + "\n"


def render_json_report(workload: WorkloadAssumptions) -> str:
    payload = {
        "assumptions": asdict(workload),
        "requirements": compute_resource_requirements(workload),
        "tiers": [t.to_dict() for t in evaluate_budget_tiers(workload)],
    }
    return json.dumps(payload, indent=2) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HorneroOS Playground cost & capacity model")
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
