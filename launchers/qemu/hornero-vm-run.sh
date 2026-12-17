#!/usr/bin/env bash
# 1-command QEMU/KVM launcher for HorneroOS QCOW2 images and Live ISOs.
# Reuses HorneroOS/qa's exact VirGL, OVMF 4M split-flash, and systemd-run cgroup conventions.
set -euo pipefail

IMAGE=""
ISO=""
RAM="4G"
CPUS="4"
GPU="auto"
EPHEMERAL=0
VERIFY_SHA256=""
VERIFY_GPG=""
DRY_RUN=0
RESOLUTION="1280x800"
OVMF_CODE="${HORNERO_OVMF_CODE:-}"
OVMF_VARS="${HORNERO_OVMF_VARS:-}"

detect_ovmf_pair() {
  if [[ -n "$OVMF_CODE" && -n "$OVMF_VARS" ]]; then
    return 0
  fi
  local pair code vars
  for pair in \
    "/usr/share/OVMF/x64/OVMF_CODE.4m.fd:/usr/share/OVMF/x64/OVMF_VARS.4m.fd" \
    "/usr/share/edk2/x64/OVMF_CODE.4m.fd:/usr/share/edk2/x64/OVMF_VARS.4m.fd" \
    "/usr/share/OVMF/OVMF_CODE_4M.fd:/usr/share/OVMF/OVMF_VARS_4M.fd" \
    "/usr/share/OVMF/OVMF_CODE.fd:/usr/share/OVMF/OVMF_VARS.fd" \
    "/usr/share/edk2/ovmf/OVMF_CODE.fd:/usr/share/edk2/ovmf/OVMF_VARS.fd" \
    "/usr/share/qemu/ovmf-x86_64-code.bin:/usr/share/qemu/ovmf-x86_64-vars.bin"
  do
    code="${pair%%:*}"
    vars="${pair#*:}"
    if [[ -f "$code" && -f "$vars" ]]; then
      OVMF_CODE="$code"
      OVMF_VARS="$vars"
      return 0
    fi
  done
  OVMF_CODE="/usr/share/OVMF/x64/OVMF_CODE.4m.fd"
  OVMF_VARS="/usr/share/OVMF/x64/OVMF_VARS.4m.fd"
}

usage() {
  cat <<'EOF'
Usage: hornero-vm-run.sh [OPTIONS]

Launch HorneroOS in QEMU/KVM using HorneroOS/qa VirGL, OVMF, and cgroup conventions.

Options:
  --image <path.qcow2>     Boot an existing HorneroOS QCOW2 disk image
  --iso <path.iso>         Boot an official HorneroOS Live ISO (optionally with --image)
  --ram <size>             Guest RAM (e.g. 4G, 4096M; default: 4G)
  --cpus <count>           Virtual CPU cores (default: 4)
  --gpu <mode>             GPU mode: auto | virgl | virtio | software (default: auto)
  --ephemeral              Create a temporary CoW overlay (requires --image) and delete on exit
  --verify-sha256 <file>   Verify target --image and/or --iso against a .sha256 checksum file
  --verify-gpg <file.sig>  Verify detached GPG signature for --image or --iso (uses gpg)
  --resolution <WxH>       Display resolution (default: 1280x800)
  --dry-run                Print the resolved QEMU command line without booting
  -h, --help               Show this help message
EOF
}

die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

parse_ram_mb() {
  local raw="${1^^}"
  if [[ "$raw" =~ ^([0-9]+)G$ ]]; then
    echo $(( BASH_REMATCH[1] * 1024 ))
  elif [[ "$raw" =~ ^([0-9]+)M$ ]]; then
    echo "${BASH_REMATCH[1]}"
  elif [[ "$raw" =~ ^[0-9]+$ ]]; then
    echo "$raw"
  else
    die "Invalid --ram value '$1' (expected e.g. 4G or 4096M)"
  fi
}

lookup_expected_sha256() {
  local target="$1"
  local sha_file="$2"
  local target_base
  target_base="$(basename -- "$target")"

  python3 - "$sha_file" "$target_base" "$target" <<'PY'
import os
import re
import sys

sha_file, target_base, target_path = sys.argv[1], sys.argv[2], sys.argv[3]
hex_re = re.compile(r"^[0-9a-fA-F]{64}$")
entries = []
bare_hashes = []

with open(sha_file, "r", encoding="utf-8") as fh:
    for raw in fh:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        digest = parts[0]
        if not hex_re.fullmatch(digest):
            print(f"error: Invalid SHA-256 format in {sha_file}", file=sys.stderr)
            raise SystemExit(1)
        if len(parts) == 1:
            bare_hashes.append(digest)
        else:
            name = parts[1].lstrip("*").strip()
            if name.startswith("./"):
                name = name[2:]
            entries.append((digest, name, os.path.basename(name)))

if entries:
    for digest, name, base in entries:
        if name == target_path or base == target_base:
            print(digest)
            raise SystemExit(0)
    print(f"error: No checksum entry matching '{target_base}' in {sha_file}", file=sys.stderr)
    raise SystemExit(1)

if len(bare_hashes) == 1:
    print(bare_hashes[0])
    raise SystemExit(0)

print(f"error: Invalid or empty checksum file: {sha_file}", file=sys.stderr)
raise SystemExit(1)
PY
}

verify_checksum() {
  local target="$1"
  local sha_file="$2"
  [[ -f "$sha_file" ]] || die "Checksum file not found: $sha_file"
  [[ -f "$target" ]] || die "Target file for checksum verification not found: $target"

  local expected actual
  expected="$(lookup_expected_sha256 "$target" "$sha_file")"
  [[ "$expected" =~ ^[0-9a-fA-F]{64}$ ]] || die "Invalid SHA-256 format in $sha_file"

  if (( DRY_RUN )); then
    printf '[dry-run] would verify SHA-256 of %s against %s (%s)\n' "$target" "$sha_file" "$expected"
    return 0
  fi

  if command -v sha256sum >/dev/null 2>&1; then
    actual="$(sha256sum "$target" | awk '{print $1}')"
  elif command -v shasum >/dev/null 2>&1; then
    actual="$(shasum -a 256 "$target" | awk '{print $1}')"
  else
    die "Neither sha256sum nor shasum is installed"
  fi

  if [[ "${actual,,}" != "${expected,,}" ]]; then
    die "SHA-256 mismatch for $target: expected $expected, got $actual"
  fi
  printf 'Verified SHA-256 for %s\n' "$target"
}

verify_gpg_signature() {
  local target="$1"
  local sig_file="$2"
  [[ -f "$sig_file" ]] || die "GPG signature file not found: $sig_file"
  [[ -f "$target" ]] || die "Target file for GPG verification not found: $target"

  if (( DRY_RUN )); then
    printf '[dry-run] would verify GPG signature %s for %s\n' "$sig_file" "$target"
    return 0
  fi

  command -v gpg >/dev/null 2>&1 || die "gpg is required for --verify-gpg"
  if ! gpg --verify "$sig_file" "$target" >/dev/null 2>&1; then
    die "GPG signature verification failed for $target ($sig_file)"
  fi
  printf 'Verified GPG signature for %s\n' "$target"
}

detect_gpu_mode() {
  local requested="$1"
  case "$requested" in
    virgl|virtio|software)
      echo "$requested"
      ;;
    auto)
      if compgen -G "/dev/dri/renderD*" >/dev/null 2>&1 && [[ -r /dev/kvm ]]; then
        echo "virgl"
      else
        echo "virtio"
      fi
      ;;
    *)
      die "Unsupported --gpu mode '$requested' (expected auto|virgl|virtio|software)"
      ;;
  esac
}

while [[ $# -gt 0 ]]; do
  case "$1" in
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
    --ram)
      [[ $# -ge 2 ]] || die "--ram requires a value"
      RAM="$2"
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
    --ephemeral)
      EPHEMERAL=1
      shift
      ;;
    --verify-sha256)
      [[ $# -ge 2 ]] || die "--verify-sha256 requires a checksum file"
      VERIFY_SHA256="$2"
      shift 2
      ;;
    --verify-gpg)
      [[ $# -ge 2 ]] || die "--verify-gpg requires a .sig file"
      VERIFY_GPG="$2"
      shift 2
      ;;
    --resolution)
      [[ $# -ge 2 ]] || die "--resolution requires WxH"
      RESOLUTION="$2"
      shift 2
      ;;
    --dry-run)
      DRY_RUN=1
      shift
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

[[ -n "$IMAGE" || -n "$ISO" ]] || die "Provide --image <path.qcow2> and/or --iso <path.iso>"
[[ "$CPUS" =~ ^[1-9][0-9]*$ ]] || die "Invalid --cpus count: $CPUS"
[[ "$RESOLUTION" =~ ^([0-9]+)x([0-9]+)$ ]] || die "Invalid --resolution '$RESOLUTION' (expected WxH)"
RES_W="${BASH_REMATCH[1]}"
RES_H="${BASH_REMATCH[2]}"
RAM_MB="$(parse_ram_mb "$RAM")"

if [[ -n "$IMAGE" && ! -f "$IMAGE" && "$DRY_RUN" -eq 0 ]]; then
  die "Disk image not found: $IMAGE"
fi
if [[ -n "$ISO" && ! -f "$ISO" && "$DRY_RUN" -eq 0 ]]; then
  die "ISO file not found: $ISO"
fi
if (( EPHEMERAL )) && [[ -z "$IMAGE" ]]; then
  die "--ephemeral requires --image <path.qcow2>"
fi

if [[ -n "$VERIFY_SHA256" ]]; then
  if [[ -n "$IMAGE" ]]; then
    verify_checksum "$IMAGE" "$VERIFY_SHA256"
  fi
  if [[ -n "$ISO" ]]; then
    verify_checksum "$ISO" "$VERIFY_SHA256"
  fi
fi

if [[ -n "$VERIFY_GPG" ]]; then
  if [[ -n "$IMAGE" && -n "$ISO" ]]; then
    die "--verify-gpg verifies a single artifact; pass either --image or --iso"
  fi
  if [[ -n "$IMAGE" ]]; then
    verify_gpg_signature "$IMAGE" "$VERIFY_GPG"
  elif [[ -n "$ISO" ]]; then
    verify_gpg_signature "$ISO" "$VERIFY_GPG"
  fi
fi

RESOLVED_GPU="$(detect_gpu_mode "$GPU")"

CACHE_BASE=""
if [[ -n "${XDG_CACHE_HOME:-}" ]]; then
  CACHE_BASE="${XDG_CACHE_HOME}/hornero-playground"
elif [[ -n "${HOME:-}" ]]; then
  CACHE_BASE="${HOME}/.cache/hornero-playground"
fi

RUNTIME_DIR=""
if (( ! DRY_RUN )); then
  if [[ -n "$CACHE_BASE" ]]; then
    (umask 077 && mkdir -p "$CACHE_BASE")
    chmod 0700 "$CACHE_BASE"
    RUNTIME_DIR="$(mktemp -d "${CACHE_BASE}/vm-XXXXXX")"
  else
    RUNTIME_DIR="$(mktemp -d "${TMPDIR:-/tmp}/hornero-playground-XXXXXX")"
  fi
  chmod 0700 "$RUNTIME_DIR"
  # shellcheck disable=SC2329
  cleanup() {
    rm -rf "$RUNTIME_DIR"
  }
  trap cleanup EXIT
else
  RUNTIME_DIR="${CACHE_BASE:-${TMPDIR:-/tmp}}/vm-dryrun"
fi

DISK_TO_BOOT="$IMAGE"
if (( EPHEMERAL )); then
  ABS_IMAGE="$IMAGE"
  if [[ "$ABS_IMAGE" != /* ]]; then
    ABS_IMAGE="$(cd -- "$(dirname -- "$IMAGE")" 2>/dev/null && pwd)/$(basename -- "$IMAGE")"
  fi
  DISK_TO_BOOT="$RUNTIME_DIR/ephemeral-overlay.qcow2"
  if (( DRY_RUN )); then
    printf '[dry-run] qemu-img create -q -f qcow2 -F qcow2 -b %q %q\n' "$ABS_IMAGE" "$DISK_TO_BOOT"
  else
    command -v qemu-img >/dev/null 2>&1 || die "qemu-img is required for --ephemeral"
    qemu-img create -q -f qcow2 -F qcow2 -b "$ABS_IMAGE" "$DISK_TO_BOOT"
  fi
fi

CMD=()
if command -v systemd-run >/dev/null 2>&1; then
  CGROUP_MAX_MB=$(( RAM_MB + 1200 ))
  CMD+=(
    systemd-run --user --scope --quiet
    "--unit=hornero-playground-$$"
    -p "MemoryMax=${CGROUP_MAX_MB}M"
    -p "MemorySwapMax=0"
    --
  )
fi

CMD+=(qemu-system-x86_64)
if [[ -r /dev/kvm && -w /dev/kvm ]]; then
  CMD+=(-enable-kvm -cpu host)
else
  printf 'warning: /dev/kvm not accessible; falling back to TCG software CPU emulation\n' >&2
  CMD+=(-cpu max)
fi

CMD+=(
  -name "hornero-playground"
  -machine q35
  -smp "$CPUS"
  -m "$RAM_MB"
)

# Detect OVMF UEFI firmware across Arch, Debian/Ubuntu, Fedora/RHEL, and openSUSE
detect_ovmf_pair
if [[ -f "$OVMF_CODE" && -f "$OVMF_VARS" ]]; then
  LOCAL_OVMF_VARS="$RUNTIME_DIR/OVMF_VARS.4m.fd"
  if (( ! DRY_RUN )); then
    cp "$OVMF_VARS" "$LOCAL_OVMF_VARS"
  fi
  CMD+=(
    -drive "if=pflash,format=raw,readonly=on,file=$OVMF_CODE"
    -drive "if=pflash,format=raw,file=$LOCAL_OVMF_VARS"
  )
else
  printf 'warning: OVMF UEFI firmware not found (install edk2-ovmf / ovmf); UEFI-only HorneroOS images may not boot\n' >&2
fi

case "$RESOLVED_GPU" in
  virgl)
    CMD+=(
      -device "virtio-vga-gl,id=hxgpu0,xres=${RES_W},yres=${RES_H}"
      -display "gtk,gl=on"
    )
    ;;
  virtio)
    CMD+=(
      -device "virtio-vga,id=hxgpu0,xres=${RES_W},yres=${RES_H}"
      -display "gtk"
    )
    ;;
  software)
    CMD+=(
      -vga std
      -display "gtk"
    )
    ;;
esac

if [[ -n "$DISK_TO_BOOT" ]]; then
  CMD+=(-drive "file=${DISK_TO_BOOT},format=qcow2,if=virtio")
fi
if [[ -n "$ISO" ]]; then
  CMD+=(
    -drive "file=${ISO},media=cdrom,readonly=on,if=ide"
    -boot "order=dc"
  )
fi

CMD+=(
  -netdev "user,id=net0"
  -device "virtio-net-pci,netdev=net0"
  -audiodev "pa,id=snd0"
  -device "ich9-intel-hda"
  -device "hda-duplex,audiodev=snd0"
  -usb
  -device qemu-xhci
  -device usb-tablet
  -device usb-kbd
)

if (( DRY_RUN )); then
  printf 'Resolved GPU mode: %s\n' "$RESOLVED_GPU"
  printf 'Command:'
  printf ' %q' "${CMD[@]}"
  printf '\n'
  exit 0
fi

command -v qemu-system-x86_64 >/dev/null 2>&1 || die "qemu-system-x86_64 is not installed"
# Do not use exec so `trap cleanup EXIT` always deletes ephemeral overlays and OVMF_VARS.
"${CMD[@]}"
exit "$?"
