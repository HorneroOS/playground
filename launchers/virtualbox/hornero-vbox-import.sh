#!/usr/bin/env bash
# Convert a HorneroOS QCOW2 image to VirtualBox VDI and create/configure a VM.
# Explicitly disables 3D acceleration because VirtualBox VMSVGA + 3D breaks
# Hyprland/Niri Wayland compositors; documents software-rendering fallback.
set -euo pipefail

VM_NAME="HorneroOS-Playground"
IMAGE=""
OUT_VDI=""
RAM_MB="4096"
CPUS="4"
VRAM_MB="128"
DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: hornero-vbox-import.sh [OPTIONS]

Convert a HorneroOS QCOW2 image to VDI and register a VirtualBox VM.

IMPORTANT VIRTUALBOX CAVEAT:
  VirtualBox 3D acceleration under VMSVGA causes black screens or crashes in
  Hyprland and Niri. This launcher EXPLICITLY sets '--accelerate-3d off' and
  configures 128 MiB VRAM. Inside the guest, set:
    LIBGL_ALWAYS_SOFTWARE=1
    QT_QUICK_BACKEND=software
  (Applied automatically by demo/apply-demo-overlay.sh -> 20-hornero-vm-gpu.conf.)

Options:
  --name <vm-name>       VirtualBox VM name (default: HorneroOS-Playground)
  --image <path.qcow2>   Source QCOW2 disk image (required)
  --out-vdi <path.vdi>   Output VDI path (default: ./<vm-name>.vdi)
  --ram-mb <megabytes>   Guest RAM in MiB (default: 4096)
  --cpus <count>         vCPU count (default: 4)
  --dry-run              Print conversion and VBoxManage commands without running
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
    --out-vdi)
      [[ $# -ge 2 ]] || die "--out-vdi requires a path"
      OUT_VDI="$2"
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

if [[ -z "$OUT_VDI" ]]; then
  OUT_VDI="./${VM_NAME}.vdi"
fi

if (( ! DRY_RUN )) && [[ ! -f "$IMAGE" ]]; then
  die "Source QCOW2 image not found: $IMAGE"
fi

run_or_print() {
  if (( DRY_RUN )); then
    printf '[dry-run]'
    printf ' %q' "$@"
    printf '\n'
  else
    "$@"
  fi
}

if (( ! DRY_RUN )); then
  command -v qemu-img >/dev/null 2>&1 || die "qemu-img is required"
  command -v VBoxManage >/dev/null 2>&1 || die "VBoxManage is required"
fi

printf 'NOTE: VirtualBox 3D acceleration will be DISABLED (--accelerate-3d off). Guest requires LIBGL_ALWAYS_SOFTWARE=1 and QT_QUICK_BACKEND=software.\n' >&2

run_or_print qemu-img convert -f qcow2 -O vdi "$IMAGE" "$OUT_VDI"
run_or_print VBoxManage createvm --name "$VM_NAME" --ostype ArchLinux_64 --register
run_or_print VBoxManage modifyvm "$VM_NAME" \
  --firmware efi \
  --memory "$RAM_MB" \
  --cpus "$CPUS" \
  --vram "$VRAM_MB" \
  --graphicscontroller vmsvga \
  --accelerate-3d off \
  --audio-driver default \
  --audio-out on \
  --nic1 nat \
  --mouse usbtablet
run_or_print VBoxManage storagectl "$VM_NAME" --name "SATA Controller" --add sata --controller IntelAhci
run_or_print VBoxManage storageattach "$VM_NAME" \
  --storagectl "SATA Controller" \
  --port 0 \
  --device 0 \
  --type hdd \
  --medium "$OUT_VDI"
