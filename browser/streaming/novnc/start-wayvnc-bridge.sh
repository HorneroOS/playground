#!/usr/bin/env bash
# Fallback noVNC / websockify bridge for environments without WebRTC/TURN.
# CAVEAT: No PipeWire audio, reduced animation smoothness, and Niri Super/Alt
# modifier keybinds may be degraded compared to the primary WebRTC pipeline.
set -euo pipefail

LISTEN_HOST="${WEBSOCKIFY_BIND_HOST:-${NOVNC_LISTEN_HOST:-127.0.0.1}}"
LISTEN_PORT="${NOVNC_LISTEN_PORT:-6080}"
TARGET_HOST="${WAYVNC_TARGET_HOST:-127.0.0.1}"
TARGET_PORT="${WAYVNC_TARGET_PORT:-5900}"
WEB_ROOT="${NOVNC_WEB_ROOT:-/usr/share/novnc}"
TOKEN_PLUGIN="${WEBSOCKIFY_TOKEN_PLUGIN:-}"
TOKEN_SOURCE="${WEBSOCKIFY_TOKEN_SOURCE:-}"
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
  --listen-host <ip>     HTTP/WebSocket bind address (default: 127.0.0.1)
  --listen-port <port>   HTTP/WebSocket listen port (default: 6080)
  --target <host:port>   Upstream VNC/wayvnc endpoint (default: 127.0.0.1:5900)
  --web-root <dir>       Path to noVNC static assets (default: /usr/share/novnc)
  --token-plugin <name>  websockify token plugin (required for non-loopback bind)
  --token-source <arg>   websockify token source argument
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
    --listen-host)
      [[ $# -ge 2 ]] || die "--listen-host requires an address"
      LISTEN_HOST="$2"
      shift 2
      ;;
    --listen-port)
      [[ $# -ge 2 ]] || die "--listen-port requires a port"
      LISTEN_PORT="$2"
      shift 2
      ;;
    --target)
      [[ $# -ge 2 ]] || die "--target requires host:port"
      [[ "$2" == *:* ]] || die "--target must be host:port"
      TARGET_HOST="${2%:*}"
      TARGET_PORT="${2##*:}"
      shift 2
      ;;
    --web-root)
      [[ $# -ge 2 ]] || die "--web-root requires a directory"
      WEB_ROOT="$2"
      shift 2
      ;;
    --token-plugin)
      [[ $# -ge 2 ]] || die "--token-plugin requires a plugin name"
      TOKEN_PLUGIN="$2"
      shift 2
      ;;
    --token-source)
      [[ $# -ge 2 ]] || die "--token-source requires an argument"
      TOKEN_SOURCE="$2"
      shift 2
      ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "Unknown option: $1" ;;
  esac
done

[[ -n "$LISTEN_HOST" ]] || die "Invalid listen host"
[[ "$LISTEN_PORT" =~ ^[1-9][0-9]*$ ]] || die "Invalid listen port: $LISTEN_PORT"
[[ "$TARGET_PORT" =~ ^[1-9][0-9]*$ ]] || die "Invalid target port: $TARGET_PORT"

if [[ "$LISTEN_HOST" != "127.0.0.1" && "$LISTEN_HOST" != "::1" && "$LISTEN_HOST" != "localhost" ]]; then
  [[ -n "$TOKEN_PLUGIN" ]] || die "Refusing unauthenticated non-loopback websockify bind (${LISTEN_HOST}); pass --token-plugin or bind to 127.0.0.1"
fi

CMD=(
  websockify
  --web="$WEB_ROOT"
)
if [[ -n "$TOKEN_PLUGIN" ]]; then
  CMD+=(--token-plugin="$TOKEN_PLUGIN")
  if [[ -n "$TOKEN_SOURCE" ]]; then
    CMD+=(--token-source="$TOKEN_SOURCE")
  fi
fi
CMD+=(
  "${LISTEN_HOST}:${LISTEN_PORT}"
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
