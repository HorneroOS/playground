#!/usr/bin/env bash
# Validate and render a libvirt domain XML for virt-manager / GNOME Boxes.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
TEMPLATE="${SCRIPT_DIR}/horneroos.xml.tmpl"

VM_NAME="horneroos-playground"
IMAGE=""
ISO=""
RAM_MB="4096"
CPUS="4"
GPU="virgl"
OVMF_CODE="${HORNERO_OVMF_CODE:-}"
if [[ -z "$OVMF_CODE" ]]; then
  for candidate in \
    /usr/share/OVMF/x64/OVMF_CODE.4m.fd \
    /usr/share/edk2/x64/OVMF_CODE.4m.fd \
    /usr/share/OVMF/OVMF_CODE_4M.fd \
    /usr/share/OVMF/OVMF_CODE.fd \
    /usr/share/edk2/ovmf/OVMF_CODE.fd \
    /usr/share/qemu/ovmf-x86_64-code.bin
  do
    if [[ -f "$candidate" ]]; then
      OVMF_CODE="$candidate"
      break
    fi
  done
  : "${OVMF_CODE:=/usr/share/OVMF/x64/OVMF_CODE.4m.fd}"
fi
OUTPUT_XML=""
DEFINE_VM=0
DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: hornero-libvirt-import.sh [OPTIONS]

Render and optionally define a HorneroOS libvirt domain XML for virt-manager / GNOME Boxes.

Options:
  --name <vm-name>       Domain name (default: horneroos-playground)
  --image <path.qcow2>   Path to HorneroOS QCOW2 disk image (required)
  --iso <path.iso>       Optional Live ISO path to attach as CD-ROM
  --ram-mb <megabytes>   Guest memory in MiB (default: 4096)
  --cpus <count>         vCPU count (default: 4)
  --gpu <virgl|virtio>   VirtIO GPU mode: virgl (accel3d='yes') or virtio (default: virgl)
  --output <path.xml>    Write rendered XML to file (default: stdout in --dry-run)
  --define               Run 'virsh define' on the rendered XML
  --dry-run              Render and validate XML without calling virsh
  -h, --help             Show this help message
EOF
}

die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

xml_escape() {
  local s="$1"
  s="${s//&/&amp;}"
  s="${s//</&lt;}"
  s="${s//>/&gt;}"
  s="${s//\"/&quot;}"
  s="${s//\'/&apos;}"
  printf '%s' "$s"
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
    --iso)
      [[ $# -ge 2 ]] || die "--iso requires a path"
      ISO="$2"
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
    --gpu)
      [[ $# -ge 2 ]] || die "--gpu requires a mode"
      GPU="$2"
      shift 2
      ;;
    --output)
      [[ $# -ge 2 ]] || die "--output requires a path"
      OUTPUT_XML="$2"
      shift 2
      ;;
    --define) DEFINE_VM=1; shift ;;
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

case "$GPU" in
  virgl)
    ACCEL_3D="yes"
    SPICE_GL="yes"
    ;;
  virtio)
    ACCEL_3D="no"
    SPICE_GL="no"
    ;;
  *)
    die "Unsupported --gpu '$GPU' (expected virgl|virtio)"
    ;;
esac

if [[ -n "$ISO" ]]; then
  ESCAPED_ISO="$(xml_escape "$ISO")"
  ISO_BLOCK="    <disk type='file' device='cdrom'>
      <driver name='qemu' type='raw'/>
      <source file='${ESCAPED_ISO}'/>
      <target dev='sda' bus='sata'/>
      <readonly/>
    </disk>"
else
  ISO_BLOCK=""
fi

RENDERED="$(
  VM_NAME_ESC="$(xml_escape "$VM_NAME")" \
  IMAGE_ESC="$(xml_escape "$IMAGE")" \
  OVMF_ESC="$(xml_escape "$OVMF_CODE")" \
  RAM_MB="$RAM_MB" \
  CPUS="$CPUS" \
  ACCEL_3D="$ACCEL_3D" \
  SPICE_GL="$SPICE_GL" \
  ISO_BLOCK="$ISO_BLOCK" \
  python3 - "$TEMPLATE" <<'PY'
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

text = Path(sys.argv[1]).read_text(encoding="utf-8")
replacements = {
    "__VM_NAME__": os.environ["VM_NAME_ESC"],
    "__RAM_MB__": os.environ["RAM_MB"],
    "__CPUS__": os.environ["CPUS"],
    "__OVMF_CODE__": os.environ["OVMF_ESC"],
    "__IMAGE_PATH__": os.environ["IMAGE_ESC"],
    "__ISO_BLOCK__": os.environ["ISO_BLOCK"],
    "__SPICE_GL__": os.environ["SPICE_GL"],
    "__ACCEL_3D__": os.environ["ACCEL_3D"],
}
for k, v in replacements.items():
    text = text.replace(k, v)
ET.fromstring(text)
sys.stdout.write(text)
PY
)"

if [[ -n "$OUTPUT_XML" ]]; then
  printf '%s' "$RENDERED" > "$OUTPUT_XML"
  printf 'Wrote libvirt XML to %s\n' "$OUTPUT_XML"
else
  printf '%s' "$RENDERED"
fi

if (( DRY_RUN )); then
  printf '\n[dry-run] XML validated cleanly; virsh define skipped\n' >&2
  exit 0
fi

if (( DEFINE_VM )); then
  command -v virsh >/dev/null 2>&1 || die "virsh is required for --define"
  tmp_xml="$(mktemp)"
  trap 'rm -f "$tmp_xml"' EXIT
  printf '%s' "$RENDERED" > "$tmp_xml"
  virsh define "$tmp_xml"
fi
