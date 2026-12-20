"""Local contributor checks for a Playground source checkout."""

import argparse
import subprocess
import sys
from pathlib import Path

CHECKS = {
    "lint": [("-m", "ruff", "check", ".")],
    "test": [("-m", "pytest", "-q")],
    "benchmarks": [
        (
            "tools/benchmark_competitive.py",
            "--check",
            "--output-md",
            "distributions/competitive-comparison.md",
        ),
        ("tools/benchmark_workstation.py", "--dry-run"),
    ],
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "target", nargs="?", choices=[*CHECKS, "all"], default="all", help="default: all"
    )
    args = parser.parse_args(argv)
    if not Path("browser/orchestrator/hornero_playground").is_dir():
        parser.error("run from the root of the HorneroOS Playground checkout")

    for name, commands in CHECKS.items():
        if args.target not in (name, "all"):
            continue
        for command in commands:
            result = subprocess.run([sys.executable, *command], shell=False)
            if result.returncode:
                return result.returncode
    return 0
