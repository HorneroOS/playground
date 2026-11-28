#!/usr/bin/env bash
# Guest-side 60 FPS Wayland + PipeWire Opus WebRTC streaming launcher.
# Uses xdg-desktop-portal screencast node + GStreamer pipewiresrc + webrtcbin/whip.
set -euo pipefail

SIGNALING_URL="${HORNERO_WEBRTC_SIGNALING:-wss://127.0.0.1:8443/ws}"
STUN_SERVER="${HORNERO_STUN_SERVER:-stun://127.0.0.1:3478}"
TARGET_FPS="${HORNERO_STREAM_FPS:-60}"
DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: guest-stream-agent.sh [OPTIONS]

Start the HorneroOS guest-side Wayland + PipeWire Opus WebRTC pipeline.

Options:
  --signaling <url>   WebRTC signaling / WHIP endpoint URL (default: wss://127.0.0.1:8443/ws)
  --stun <url>        STUN server URI (default: stun://127.0.0.1:3478)
  --fps <rate>        Target video frame rate (default: 60)
  --dry-run           Print the GStreamer pipeline without executing
  -h, --help          Show this help message
EOF
}

die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --signaling)
      [[ $# -ge 2 ]] || die "--signaling requires a URL"
      SIGNALING_URL="$2"
      shift 2
      ;;
    --stun)
      [[ $# -ge 2 ]] || die "--stun requires a URI"
      STUN_SERVER="$2"
      shift 2
      ;;
    --fps)
      [[ $# -ge 2 ]] || die "--fps requires a frame rate"
      TARGET_FPS="$2"
      shift 2
      ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "Unknown option: $1" ;;
  esac
done

[[ "$TARGET_FPS" =~ ^[1-9][0-9]*$ ]] || die "Invalid --fps value: $TARGET_FPS"
[[ "$SIGNALING_URL" =~ ^wss?:// ]] || die "Invalid --signaling URL (expected wss:// or ws://): $SIGNALING_URL"

# GStreamer pipeline: Wayland PipeWire screencast + PipeWire Opus audio -> WebRTC
GST_ARGS=(
  gst-launch-1.0 -e
  webrtcbin name=wb "stun-server=${STUN_SERVER}"
  pipewiresrc do-timestamp=true "keepalive-time=1000"
  ! "video/x-raw,framerate=${TARGET_FPS}/1"
  ! videoconvert
  ! queue max-size-buffers=2 leaky=downstream
  ! vp8enc deadline=1 cpu-used=6 target-bitrate=4000000 keyframe-max-dist=60
  ! rtpvp8pay pt=96
  ! "application/x-rtp,media=video,encoding-name=VP8,payload=96"
  ! wb.
  pipewiresrc do-timestamp=true
  ! audioconvert
  ! audioresample
  ! opusenc bitrate=96000
  ! rtpopuspay pt=97
  ! "application/x-rtp,media=audio,encoding-name=OPUS,payload=97"
  ! wb.
)

if (( DRY_RUN )); then
  printf '[dry-run] signaling=%s\n' "$SIGNALING_URL"
  printf '[dry-run] pipeline:'
  printf ' %q' "${GST_ARGS[@]}"
  printf '\n'
  exit 0
fi

command -v gst-launch-1.0 >/dev/null 2>&1 || die "gst-launch-1.0 is required"
if [[ -z "${WAYLAND_DISPLAY:-}" ]]; then
  die "WAYLAND_DISPLAY is not set; run inside an active Hyprland or Niri session"
fi

printf 'Starting HorneroOS PipeWire -> WebRTC stream toward %s\n' "$SIGNALING_URL"
exec "${GST_ARGS[@]}"
