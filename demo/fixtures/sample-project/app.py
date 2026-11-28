#!/usr/bin/env python3
"""Synthetic local workspace sample application for HorneroOS demos."""

from __future__ import annotations

import argparse
import json
import os
import platform
from dataclasses import asdict, dataclass


@dataclass(frozen=True, slots=True)
class DesktopSnapshot:
    """Synthetic system snapshot for terminal and IDE walkthroughs."""

    host: str
    arch: str
    desktop: str
    session_type: str
    sample_services: tuple[str, ...]


def build_snapshot() -> DesktopSnapshot:
    return DesktopSnapshot(
        host=platform.node() or "hornero-demo",
        arch=platform.machine() or "x86_64",
        desktop=os.environ.get("XDG_CURRENT_DESKTOP", "Hyprland"),
        session_type=os.environ.get("XDG_SESSION_TYPE", "wayland"),
        sample_services=("quickshell", "pipewire", "wireplumber", "hornero-daemon"),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HorneroOS sample workspace diagnostic")
    parser.add_argument("--format", choices=("summary", "json"), default="summary")
    args = parser.parse_args(argv)
    snap = build_snapshot()
    if args.format == "json":
        print(json.dumps(asdict(snap), indent=2))
    else:
        print(f"Host: {snap.host} ({snap.arch})")
        print(f"Compositor: {snap.desktop} via {snap.session_type}")
        print(f"Services: {', '.join(snap.sample_services)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
