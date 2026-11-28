#!/usr/bin/env bash
# Deterministic synthetic terminal walkthrough for HorneroOS Demo Studio captures.
set -euo pipefail

printf '=== HorneroOS Playground Terminal Tour ===\n'
printf 'Kernel: %s (%s)\n' "$(uname -s)" "$(uname -m)"
printf 'Desktop: %s\n' "${XDG_CURRENT_DESKTOP:-Hyprland}"
printf 'Session Type: %s\n' "${XDG_SESSION_TYPE:-wayland}"

if command -v horneroctl >/dev/null 2>&1; then
  horneroctl --version || true
else
  printf 'horneroctl: simulated-demo-preview (run inside live HorneroOS guest for real IPC)\n'
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SAMPLE_APP="${SCRIPT_DIR}/../sample-project/app.py"
if [[ -f "$SAMPLE_APP" ]]; then
  python3 "$SAMPLE_APP" --format summary
fi
