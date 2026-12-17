#!/usr/bin/env bash
# Generate a macOS UTM (.utm) bundle for HorneroOS x86_64.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
TEMPLATE="${SCRIPT_DIR}/config.plist.tmpl"

VM_NAME="HorneroOS"
IMAGE=""
OUT_BUNDLE=""
RAM_MB="4096"
CPUS="4"
HYPERVISOR="false"
DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: build-utm-bundle.sh [OPTIONS]

Build a macOS UTM (.utm) directory bundle for HorneroOS x86_64.

HONEST CAVEAT:
  Apple Hypervisor.framework cannot virtualize x86_64 guests on Apple Silicon
  (M1-M4). UTM will use QEMU TCG software CPU emulation on Apple Silicon,
  which makes Hyprland/Niri + Quickshell noticeably sluggish compared to native
  x86_64 KVM.

Options:
  --name <name>          VM display name (default: HorneroOS)
  --image <path.qcow2>   Path to HorneroOS QCOW2 disk image (required)
  --out <path.utm>       Output .utm bundle path (default: ./<name>.utm)
  --ram-mb <megabytes>   Guest memory in MiB (default: 4096)
  --cpus <count>         vCPU count (default: 4)
  --dry-run              Render and validate config.plist without copying disk image
  -h, --help             Show this help message
EOF
}

die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --name)
      [[ $# -ge 2 ]] || die "--name requires a value"
      VM_NAME="$2"
      shift 2
      ;;
    --image)
      [[ $# -ge 2 ]] || die "--image requires a path"
      IMAGE="$2"
      shift 2
      ;;
    --out)
      [[ $# -ge 2 ]] || die "--out requires a path"
      OUT_BUNDLE="$2"
      shift 2
      ;;
    --ram-mb)
      [[ $# -ge 2 ]] || die "--ram-mb requires a value"
      RAM_MB="$2"
      shift 2
      ;;
    --cpus)
      [[ $# -ge 2 ]] || die "--cpus requires a count"
      CPUS="$2"
      shift 2
      ;;
    --hypervisor)
      HYPERVISOR="true"
      shift
      ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "Unknown option: $1" ;;
  esac
done

[[ -n "$IMAGE" ]] || die "--image <path.qcow2> is required"
[[ "$VM_NAME" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$ ]] || die "Invalid --name: $VM_NAME"
[[ "$RAM_MB" =~ ^[1-9][0-9]*$ ]] || die "Invalid --ram-mb: $RAM_MB"
[[ "$CPUS" =~ ^[1-9][0-9]*$ ]] || die "Invalid --cpus: $CPUS"
[[ -f "$TEMPLATE" ]] || die "Template not found: $TEMPLATE"

if [[ -z "$OUT_BUNDLE" ]]; then
  OUT_BUNDLE="./${VM_NAME}.utm"
fi

if (( ! DRY_RUN )) && [[ ! -f "$IMAGE" ]]; then
  die "Disk image not found: $IMAGE"
fi

DISK_NAME="$(basename -- "$IMAGE")"

printf 'WARNING: HorneroOS is x86_64. On Apple Silicon (arm64), UTM falls back to QEMU TCG software CPU emulation (slow for Wayland animations).\n' >&2

PLIST_CONTENT="$(
  VM_NAME="$VM_NAME" \
  DISK_NAME="$DISK_NAME" \
  RAM_MB="$RAM_MB" \
  CPUS="$CPUS" \
  HYPERVISOR="$HYPERVISOR" \
  python3 - "$TEMPLATE" <<'PY'
import os
import plistlib
import sys
import uuid
from pathlib import Path
from xml.sax.saxutils import escape

text = Path(sys.argv[1]).read_text(encoding="utf-8")
replacements = {
    "__VM_NAME__": escape(os.environ["VM_NAME"]),
    "__DISK_NAME__": escape(os.environ["DISK_NAME"]),
    "__DISK_UUID__": str(uuid.uuid4()).upper(),
    "__VM_UUID__": str(uuid.uuid4()).upper(),
    "__MAC_ADDRESS__": "52:54:00:48:4F:52",
    "__RAM_MB__": os.environ["RAM_MB"],
    "__CPUS__": os.environ["CPUS"],
    "__HYPERVISOR__": "<true/>" if os.environ.get("HYPERVISOR") == "true" else "<false/>",
}
for k, v in replacements.items():
    text = text.replace(k, v)
plistlib.loads(text.encode("utf-8"))
sys.stdout.write(text)
PY
)"

if (( DRY_RUN )); then
  printf '[dry-run] Validated UTM plist for bundle %s\n' "$OUT_BUNDLE"
  printf '%s' "$PLIST_CONTENT"
  exit 0
fi

mkdir -p "${OUT_BUNDLE}/Data"
printf '%s' "$PLIST_CONTENT" > "${OUT_BUNDLE}/config.plist"
cp "$IMAGE" "${OUT_BUNDLE}/Data/${DISK_NAME}"
printf 'Created UTM bundle at %s\n' "$OUT_BUNDLE"
