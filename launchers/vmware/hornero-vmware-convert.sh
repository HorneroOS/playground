#!/usr/bin/env bash
# Convert a HorneroOS QCOW2 image to VMDK and render a VMware Workstation/Fusion .vmx.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
TEMPLATE="${SCRIPT_DIR}/horneroos.vmx.tmpl"

VM_NAME="HorneroOS-Playground"
IMAGE=""
OUT_DIR="./HorneroOS-Playground.vmwarevm"
RAM_MB="4096"
CPUS="4"
DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: hornero-vmware-convert.sh [OPTIONS]

Convert a HorneroOS QCOW2 image to stream-optimized VMDK and emit a .vmx config
with svga.enable3d = "TRUE" for VMware Workstation / Fusion (vmwgfx).

Options:
  --name <vm-name>       VM display name (default: HorneroOS-Playground)
  --image <path.qcow2>   Source QCOW2 disk image (required)
  --out-dir <dir>        Output directory for .vmdk and .vmx (default: ./HorneroOS-Playground.vmwarevm)
  --ram-mb <megabytes>   Guest memory in MiB (default: 4096)
  --cpus <count>         vCPU count (default: 4)
  --dry-run              Validate and print rendered .vmx without converting disk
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
    --out-dir)
      [[ $# -ge 2 ]] || die "--out-dir requires a directory"
      OUT_DIR="$2"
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
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "Unknown option: $1" ;;
  esac
done

[[ -n "$IMAGE" ]] || die "--image <path.qcow2> is required"
[[ "$VM_NAME" =~ ^[a-zA-Z0-9._-]+$ ]] || die "Invalid --name: $VM_NAME"
[[ "$RAM_MB" =~ ^[1-9][0-9]*$ ]] || die "Invalid --ram-mb: $RAM_MB"
[[ "$CPUS" =~ ^[1-9][0-9]*$ ]] || die "Invalid --cpus: $CPUS"
[[ -f "$TEMPLATE" ]] || die "Template not found: $TEMPLATE"

VMDK_NAME="${VM_NAME}.vmdk"
VMDK_PATH="${OUT_DIR}/${VMDK_NAME}"
VMX_PATH="${OUT_DIR}/${VM_NAME}.vmx"

if (( ! DRY_RUN )) && [[ ! -f "$IMAGE" ]]; then
  die "Source QCOW2 image not found: $IMAGE"
fi

VMX_CONTENT="$(
  VM_NAME="$VM_NAME" \
  VMDK_NAME="$VMDK_NAME" \
  RAM_MB="$RAM_MB" \
  CPUS="$CPUS" \
  python3 - "$TEMPLATE" <<'PY'
import os
import sys
from pathlib import Path

text = Path(sys.argv[1]).read_text(encoding="utf-8")
notes = (
    'annotation = "HorneroOS VMware (vmwgfx SVGA3D). If Quickshell stalls on '
    'EGL dmabuf, set QSG_RHI_BACKEND=opengl or QSG_RHI_BACKEND=software."'
)
replacements = {
    "__VM_NAME__": os.environ["VM_NAME"],
    "__VMDK_NAME__": os.environ["VMDK_NAME"],
    "__RAM_MB__": os.environ["RAM_MB"],
    "__CPUS__": os.environ["CPUS"],
    "__VMX_NOTES__": notes,
}
for k, v in replacements.items():
    text = text.replace(k, v)
sys.stdout.write(text)
PY
)"

if (( DRY_RUN )); then
  printf '[dry-run] qemu-img convert -f qcow2 -O vmdk -o subformat=streamOptimized %q %q\n' "$IMAGE" "$VMDK_PATH"
  printf '[dry-run] Would write %s:\n' "$VMX_PATH"
  printf '%s' "$VMX_CONTENT"
  exit 0
fi

command -v qemu-img >/dev/null 2>&1 || die "qemu-img is required"
mkdir -p "$OUT_DIR"
qemu-img convert -f qcow2 -O vmdk -o subformat=streamOptimized "$IMAGE" "$VMDK_PATH"
printf '%s' "$VMX_CONTENT" > "$VMX_PATH"
printf 'Created VMware bundle in %s\n' "$OUT_DIR"
