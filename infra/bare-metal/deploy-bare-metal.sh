#!/usr/bin/env bash
# Generic bare-metal KVM deployment script for HorneroOS Playground.
# Zero cloud vendor lock-in, zero Kubernetes, zero Redis, zero PostgreSQL.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

HOST_USER="hornero-pg"
INSTALL_DIR="/opt/hornero-playground"
DATA_DIR="/var/lib/hornero"
LOG_DIR="/var/log/hornero-playground"
ENV_DIR="/etc/hornero-playground"
BASE_IMAGE="${DATA_DIR}/horneroos.qcow2"
DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: deploy-bare-metal.sh [OPTIONS]

Deploy HorneroOS Playground onto any generic Linux x86_64 KVM host
(Debian, Ubuntu, Arch Linux, or bare-metal server).

Options:
  --dry-run             Print planned installation steps without mutating the host
  --host-user <user>    Dedicated unprivileged service user (default: hornero-pg)
  --install-dir <dir>   Target application install directory (default: /opt/hornero-playground)
  --base-image <path>   Path to verified HorneroOS base QCOW2 image (default: /var/lib/hornero/horneroos.qcow2)
  -h, --help            Show this help message
EOF
}

die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

run_cmd() {
  if (( DRY_RUN )); then
    printf '[dry-run]'
    printf ' %q' "$@"
    printf '\n'
    return 0
  fi
  "$@"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --host-user)
      [[ $# -ge 2 ]] || die "--host-user requires a username"
      HOST_USER="$2"
      shift 2
      ;;
    --install-dir)
      [[ $# -ge 2 ]] || die "--install-dir requires a path"
      INSTALL_DIR="$2"
      shift 2
      ;;
    --base-image)
      [[ $# -ge 2 ]] || die "--base-image requires a path"
      BASE_IMAGE="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      die "Unknown option: $1"
      ;;
  esac
done

[[ "$HOST_USER" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] || die "Invalid --host-user: $HOST_USER"
[[ "$INSTALL_DIR" == /* ]] || die "--install-dir must be an absolute path: $INSTALL_DIR"
[[ "$BASE_IMAGE" == /* ]] || die "--base-image must be an absolute path: $BASE_IMAGE"

if (( ! DRY_RUN )); then
  [[ "$(id -u)" -eq 0 ]] || die "Run as root (or pass --dry-run to preview)"
  [[ -e /dev/kvm ]] || die "/dev/kvm not found; enable KVM virtualization on this host"
  command -v qemu-system-x86_64 >/dev/null 2>&1 || die "qemu-system-x86_64 is required"
  command -v qemu-img >/dev/null 2>&1 || die "qemu-img is required"
  command -v python3 >/dev/null 2>&1 || die "python3 (>= 3.12) is required"
  command -v nft >/dev/null 2>&1 || die "nftables (nft) is required"
  [[ -f "$BASE_IMAGE" ]] || die "Base QCOW2 image not found at $BASE_IMAGE"
fi

if (( DRY_RUN )) || ! id -u "$HOST_USER" >/dev/null 2>&1; then
  run_cmd useradd --system --home-dir "$DATA_DIR" --shell /usr/sbin/nologin "$HOST_USER"
fi
run_cmd usermod -aG kvm "$HOST_USER"

run_cmd install -d -m 0755 "$INSTALL_DIR"
run_cmd install -d -m 0750 -o "$HOST_USER" -g "$HOST_USER" "$DATA_DIR" "${DATA_DIR}/overlays" "${DATA_DIR}/presenter"
run_cmd install -d -m 0750 -o "$HOST_USER" -g "$HOST_USER" "$LOG_DIR"
run_cmd install -d -m 0750 -o root -g "$HOST_USER" "$ENV_DIR"

run_cmd cp -a "${REPO_ROOT}/browser" "${REPO_ROOT}/profiles" "${REPO_ROOT}/pyproject.toml" "$INSTALL_DIR/"

if (( DRY_RUN )); then
  printf '[dry-run] write %s/orchestrator.env (mode 0640) if absent\n' "$ENV_DIR"
elif [[ ! -f "${ENV_DIR}/orchestrator.env" ]]; then
  umask 027
  cat > "${ENV_DIR}/orchestrator.env" <<EOF
HORNERO_PG_HOST=127.0.0.1
HORNERO_PG_PORT=8080
HORNERO_PG_MAX_SESSIONS=8
HORNERO_PG_MAX_QUEUE_SIZE=10
HORNERO_PG_SESSION_TTL=1200
HORNERO_PG_IDLE_TIMEOUT=300
HORNERO_PG_RATE_LIMIT=3
HORNERO_PG_EGRESS_MODE=restrict
HORNERO_PG_BACKEND=webrtc
HORNERO_PG_BASE_IMAGE=${BASE_IMAGE}
HORNERO_PG_OVERLAY_DIR=${DATA_DIR}/overlays
HORNERO_PG_PRESENTER_DATA_DIR=${DATA_DIR}/presenter
PYTHONPATH=${INSTALL_DIR}/browser/orchestrator
EOF
  chown root:"$HOST_USER" "${ENV_DIR}/orchestrator.env"
  chmod 0640 "${ENV_DIR}/orchestrator.env"
fi

run_cmd install -m 0644 "${SCRIPT_DIR}/hornero-playground-orchestrator.service" /etc/systemd/system/hornero-playground-orchestrator.service
run_cmd install -m 0644 "${SCRIPT_DIR}/hornero-playground-reaper.service" /etc/systemd/system/hornero-playground-reaper.service
run_cmd install -m 0644 "${SCRIPT_DIR}/hornero-playground-reaper.timer" /etc/systemd/system/hornero-playground-reaper.timer
run_cmd install -m 0644 "${SCRIPT_DIR}/logrotate-hornero-playground" /etc/logrotate.d/hornero-playground
run_cmd install -m 0644 "${SCRIPT_DIR}/nftables-egress.nft" /etc/nftables.d/hornero-playground.nft
run_cmd install -m 0644 "${SCRIPT_DIR}/Caddyfile" /etc/caddy/Caddyfile

run_cmd nft -c -f /etc/nftables.d/hornero-playground.nft
run_cmd systemctl daemon-reload
run_cmd systemctl enable --now hornero-playground-orchestrator.service
run_cmd systemctl enable --now hornero-playground-reaper.timer

printf 'HorneroOS Playground bare-metal setup complete (%s).\n' "$INSTALL_DIR"
