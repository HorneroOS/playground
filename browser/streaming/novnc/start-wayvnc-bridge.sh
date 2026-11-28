#!/usr/bin/env bash
# Fallback noVNC / websockify bridge for environments without WebRTC/TURN.
# CAVEAT: No PipeWire audio, reduced animation smoothness, and Niri Super/Alt
# modifier keybinds may be degraded compared to the primary WebRTC pipeline.
set -euo pipefail

LISTEN_PORT="${NOVNC_LISTEN_PORT:-6080}"
TARGET_HOST="${WAYVNC_TARGET_HOST:-127.0.0.1}"
TARGET_PORT="${WAYVNC_TARGET_PORT:-5900}"
WEB_ROOT="${NOVNC_WEB_ROOT:-/usr/share/novnc}"
DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: start-wayvnc-bridge.sh [OPTIONS]

Start the fallback websockify + noVNC bridge for HorneroOS VMs.

CAVEAT:
  noVNC fallback provides NO audio and reduced animation frame rate; Hyprland
  blurs/animations are degraded and Niri Super/Alt keybinds may misbehave.
  Prefer the primary WebRTC pipeline in browser/streaming/webrtc/.

Options:
  --listen-port <port>   HTTP/WebSocket listen port (default: 6080)
  --target <host:port>   Upstream VNC/wayvnc endpoint (default: 127.0.0.1:5900)
  --web-root <dir>       Path to noVNC static assets (default: /usr/share/novnc)
  --dry-run              Print the websockify command without executing
  -h, --help             Show this help message
EOF
}

die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --listen-port) LISTEN_PORT="$2"; shift 2 ;;
    --target)
      [[ "$2" == *:* ]] || die "--target must be host:port"
      TARGET_HOST="${2%:*}"
      TARGET_PORT="${2##*:}"
      shift 2
      ;;
    --web-root) WEB_ROOT="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "Unknown option: $1" ;;
  esac
done

[[ "$LISTEN_PORT" =~ ^[1-9][0-9]*$ ]] || die "Invalid listen port: $LISTEN_PORT"
[[ "$TARGET_PORT" =~ ^[1-9][0-9]*$ ]] || die "Invalid target port: $TARGET_PORT"

CMD=(
  websockify
  --web="$WEB_ROOT"
  "0.0.0.0:${LISTEN_PORT}"
  "${TARGET_HOST}:${TARGET_PORT}"
)

printf 'CAVEAT: noVNC fallback active (no audio; reduced Wayland animation fidelity).\n' >&2

if (( DRY_RUN )); then
  printf '[dry-run]'
  printf ' %q' "${CMD[@]}"
  printf '\n'
  exit 0
fi

command -v websockify >/dev/null 2>&1 || die "websockify is required"
exec "${CMD[@]}"
