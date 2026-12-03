#!/usr/bin/env python3
"""Validator and Markdown renderer for the HorneroOS competitive comparison matrix.

Enforces strict separation between verified architectural specifications (with cited
sources) and live bare-metal benchmarks. Any distribution or kernel not booted and
measured on metal MUST carry ``measurement_status = "not_measured_on_metal"`` and
``metrics = null`` — fabricated numbers fail validation.

Example usage:
    python3 tools/benchmark_competitive.py --check
    python3 tools/benchmark_competitive.py \\
      --baseline-json distributions/benchmarks/colibri-baseline.json \\
      --write-matrix distributions/competitive-matrix.json \\
      --output-md distributions/competitive-comparison.md
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MATRIX_PATH = REPO_ROOT / "distributions/competitive-matrix.json"
DEFAULT_MARKDOWN_PATH = REPO_ROOT / "distributions/competitive-comparison.md"
EXPECTED_DISTRO_IDS = (
    "horneroos",
    "omarchy",
    "cachyos",
    "bazzite",
    "universal-blue",
    "fedora",
    "nobara",
)
REQUIRED_ARCH_KEYS = (
    "base_model",
    "desktop_compositor",
    "kernel_provider_model",
    "sched_ext_scx",
    "secure_boot_eac_v2",
    "epic_fortnite_gaming",
    "workstation_slice_isolation",
    "sources",
)


def validate_competitive_matrix(matrix: dict[str, Any]) -> list[str]:
    """Validate competitive matrix schema and zero-fabrication invariants."""
    errors: list[str] = []
    if matrix.get("schema_version") != "hornero-competitive-matrix/v1":
        errors.append(f"Unexpected schema_version: {matrix.get('schema_version')!r}")

    distros = matrix.get("distributions")
    if not isinstance(distros, list):
        return ["distributions must be a list"]

    seen_ids = [d.get("id") for d in distros if isinstance(d, dict)]
    if tuple(seen_ids) != EXPECTED_DISTRO_IDS:
        errors.append(
            f"Expected distributions in order {EXPECTED_DISTRO_IDS!r}, got {tuple(seen_ids)!r}"
        )

    for entry in distros:
        if not isinstance(entry, dict):
            errors.append("Every distribution entry must be an object")
            continue
        distro_id = str(entry.get("id", "<unknown>"))
        arch = entry.get("verified_architecture_specs")
        if not isinstance(arch, dict):
            errors.append(f"{distro_id}: missing verified_architecture_specs")
        else:
            for key in REQUIRED_ARCH_KEYS:
                val = arch.get(key)
                if key == "sources":
                    if not isinstance(val, list) or not val:
                        errors.append(f"{distro_id}: sources must be a non-empty list")
                elif not isinstance(val, str) or not val.strip():
                    errors.append(f"{distro_id}: missing non-empty architectural field {key!r}")

        bench = entry.get("live_host_benchmarks")
        if not isinstance(bench, dict):
            errors.append(f"{distro_id}: missing live_host_benchmarks")
            continue

        status = bench.get("measurement_status")
        if status == "not_measured_on_metal":
            if bench.get("metrics") is not None:
                errors.append(
                    f"{distro_id}: unmeasured distro MUST have metrics=null (no fabricated numbers)"
                )
            if not bench.get("gate"):
                errors.append(f"{distro_id}: unmeasured distro MUST declare a gate")
        elif status == "measured_on_colibri_baseline":
            if distro_id != "horneroos":
                errors.append(f"{distro_id}: unexpected colibri baseline attribution")
        else:
            errors.append(f"{distro_id}: invalid measurement_status {status!r}")

    return errors


def merge_colibri_baseline(
    matrix: dict[str, Any],
    baseline: dict[str, Any],
    *,
    artifact_relpath: str = "distributions/benchmarks/colibri-baseline.json",
) -> dict[str, Any]:
    """Attach verified ``colibri`` baseline metrics into the HorneroOS matrix entry."""
    if baseline.get("schema_version") != "hornero-workstation-benchmark/v1":
        raise ValueError("baseline report schema_version mismatch")
    if not baseline.get("executed"):
        raise ValueError("refusing to merge non-executed dry-run baseline")

    host = baseline["host"]
    benches = baseline["benchmarks"]
    mw = benches["mixed_workload_responsiveness"]
    idle = mw["idle_wakeup_jitter"]["summary"]
    load = mw["under_capped_load_wakeup_jitter"]["summary"]
    cli_probes = benches["horneroctl_cli_latency"].get("probes", {})
    version_probe = cli_probes.get("version", {}).get("summary")
    mode_probe = cli_probes.get("mode_status", {}).get("summary")

    metrics = {
        "hostname": host["hostname"],
        "kernel_release": host["kernel_release"],
        "cpu_model": host["cpu_model"],
        "cpu_cores": host["cpu_cores"],
        "effective_scheduler": host["effective_scheduler"],
        "sched_ext_supported": host["sched_ext_supported"],
        "idle_wakeup_jitter_ms": {
            "n": idle["n"],
            "median": idle["median_ms"],
            "p95": idle["p95_ms"],
            "stddev": idle["stddev_ms"],
        },
        "capped_load_wakeup_jitter_ms": {
            "n": load["n"],
            "median": load["median_ms"],
            "p95": load["p95_ms"],
            "stddev": load["stddev_ms"],
        },
        "horneroctl_version_ms": (
            {
                "n": version_probe["n"],
                "median": version_probe["median_ms"],
                "p95": version_probe["p95_ms"],
                "stddev": version_probe["stddev_ms"],
            }
            if version_probe
            else None
        ),
        "horneroctl_mode_status_ms": (
            {
                "n": mode_probe["n"],
                "median": mode_probe["median_ms"],
                "p95": mode_probe["p95_ms"],
                "stddev": mode_probe["stddev_ms"],
            }
            if mode_probe
            else None
        ),
    }

    updated = json.loads(json.dumps(matrix))
    for entry in updated["distributions"]:
        if entry["id"] == "horneroos":
            entry["live_host_benchmarks"] = {
                "measurement_status": "measured_on_colibri_baseline",
                "gate": None,
                "artifact_path": artifact_relpath,
                "host_summary": (
                    f"{host['hostname']} ({host['cpu_model']}, {host['cpu_cores']} CPUs, "
                    f"{host['kernel_release']}, {host['effective_scheduler']})"
                ),
                "metrics": metrics,
            }
            break
    return updated


def render_competitive_markdown(matrix: dict[str, Any]) -> str:
    """Render truthful Markdown separating architectural specs from live host benchmarks."""
    lines = [
        "# HorneroOS Competitive Comparison Matrix & Benchmark Methodology",
        "",
        f"> **Methodology:** {matrix['methodology']['policy']}",
        f"> **Reference Host:** `{matrix['methodology']['reference_host']}`",
        "",
        "## 1. Verified Architectural & Capability Matrix",
        "",
        "| Distribution | Base / Model | Desktop / Compositor | Kernel Provider Model | "
        "`sched-ext` / SCX | Secure Boot / EAC Linux v2 | Epic / Fortnite / Gaming | "
        "Workstation Slice Isolation |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for entry in matrix["distributions"]:
        a = entry["verified_architecture_specs"]
        lines.append(
            f"| **{entry['name']}** | {a['base_model']} | {a['desktop_compositor']} | "
            f"{a['kernel_provider_model']} | {a['sched_ext_scx']} | {a['secure_boot_eac_v2']} | "
            f"{a['epic_fortnite_gaming']} | {a['workstation_slice_isolation']} |"
        )

    lines.extend(
        [
            "",
            "## 2. Live Measured Bare-Metal Benchmarks (Zero Fabricated Numbers)",
            "",
            "| Distribution | Measurement Status | Gate | Idle Wakeup (median / p95 ms, n) | "
            "Capped-Load Wakeup (median / p95 ms, n) | Evidence Artifact |",
            "|---|---|---|---|---|---|",
        ]
    )
    for entry in matrix["distributions"]:
        b = entry["live_host_benchmarks"]
        m = b.get("metrics")
        if m is None:
            lines.append(
                f"| **{entry['name']}** | `{b['measurement_status']}` | `{b['gate']}` | "
                f"Not measured on metal | Not measured on metal | `none` |"
            )
        else:
            idle = m["idle_wakeup_jitter_ms"]
            load = m["capped_load_wakeup_jitter_ms"]
            lines.append(
                f"| **{entry['name']}** | `{b['measurement_status']}` | `none` | "
                f"`{idle['median']} / {idle['p95']} ms (n={idle['n']})` | "
                f"`{load['median']} / {load['p95']} ms (n={load['n']})` | "
                f"`{b['artifact_path']}` |"
            )

    lines.extend(["", "## 3. Verified Sources", ""])
    for entry in matrix["distributions"]:
        sources = ", ".join(f"`{s}`" for s in entry["verified_architecture_specs"]["sources"])
        lines.append(f"- **{entry['name']}:** {sources}")

    return "\n".join(lines) + "\n"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Validate and render HorneroOS competitive comparison matrix"
    )
    parser.add_argument(
        "--matrix",
        type=Path,
        default=DEFAULT_MATRIX_PATH,
        help=f"Path to competitive-matrix.json (default: {DEFAULT_MATRIX_PATH})",
    )
    parser.add_argument(
        "--baseline-json",
        type=Path,
        default=None,
        help="Optional executed colibri baseline JSON from benchmark_workstation.py to merge",
    )
    parser.add_argument(
        "--write-matrix",
        type=Path,
        default=None,
        help="Optional path to write updated competitive-matrix.json",
    )
    parser.add_argument(
        "--output-md",
        type=Path,
        default=None,
        help="Optional path to write competitive-comparison.md",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate matrix invariants (and check --output-md freshness if provided)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    matrix = json.loads(args.matrix.read_text(encoding="utf-8"))

    if args.baseline_json is not None:
        baseline = json.loads(args.baseline_json.read_text(encoding="utf-8"))
        try:
            rel = str(args.baseline_json.relative_to(REPO_ROOT))
        except ValueError:
            rel = str(args.baseline_json)
        matrix = merge_colibri_baseline(matrix, baseline, artifact_relpath=rel)

    errors = validate_competitive_matrix(matrix)
    if errors:
        for err in errors:
            print(f"error: {err}", file=sys.stderr)
        return 2

    md_text = render_competitive_markdown(matrix)

    if args.check:
        if args.output_md is not None:
            if not args.output_md.is_file():
                print(f"error: missing {args.output_md}", file=sys.stderr)
                return 2
            current_md = args.output_md.read_text(encoding="utf-8")
            if current_md != md_text:
                print(
                    f"error: {args.output_md} is out of date with {args.matrix}",
                    file=sys.stderr,
                )
                return 2
        print("COMPETITIVE-MATRIX-OK")
        return 0

    if args.write_matrix is not None:
        args.write_matrix.parent.mkdir(parents=True, exist_ok=True)
        args.write_matrix.write_text(json.dumps(matrix, indent=2) + "\n", encoding="utf-8")

    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(md_text, encoding="utf-8")
    else:
        print(md_text, end="")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
