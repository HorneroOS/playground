#!/usr/bin/env bash
# Apply the ephemeral HorneroOS Playground demo overlay onto a mounted guest root
# (or a temporary staging directory via --target-root for hermetic testing).
#
# Never leaks VM-specific hacks into HorneroOS/config.
set -euo pipefail

TARGET_ROOT=""
DEMO_USER="hornero"
DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: apply-demo-overlay.sh [OPTIONS]

Seed the HorneroOS Playground demo guest overlay onto a guest root filesystem.

What it configures:
  1. TTY1 autologin for the demo user (`getty@tty1.service.d/autologin.conf`)
  2. Idle/lock timeouts disabled in `shell.json` and `hypridle.conf`
  3. VM GPU compatibility hook (`20-hornero-vm-gpu.conf` + `profile.d` detector)
  4. Curated `/home/<user>/Workspace` with demo README, sample project, Music/Notes
  5. Welcome First Flight state ready (no stale seen markers)

Options:
  --target-root <dir>   Guest root directory to mutate (required for safety)
  --user <name>         Demo user account name (default: hornero)
  --dry-run             Validate paths and print planned actions without writing
  -h, --help            Show this help message
EOF
}

die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --target-root)
      [[ $# -ge 2 ]] || die "--target-root requires a directory"
      TARGET_ROOT="$2"
      shift 2
      ;;
    --user)
      [[ $# -ge 2 ]] || die "--user requires a username"
      DEMO_USER="$2"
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

[[ -n "$TARGET_ROOT" ]] || die "--target-root <dir> is required (pass '/' explicitly only inside an image build chroot)"
[[ "$DEMO_USER" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] || die "Invalid --user name: $DEMO_USER"
[[ ! -L "$TARGET_ROOT" ]] || die "Refusing symlinked --target-root: $TARGET_ROOT"

if [[ "$TARGET_ROOT" != "/" ]]; then
  TARGET_ROOT="${TARGET_ROOT%/}"
fi

# Verify no component along a relative path under TARGET_ROOT is a symlink.
check_no_symlinks() {
  local rel_path="$1"
  local current="${TARGET_ROOT:-/}"
  if [[ "$TARGET_ROOT" == "/" ]]; then
    current=""
  fi
  local IFS='/'
  read -ra parts <<< "$rel_path"
  for part in "${parts[@]}"; do
    [[ -n "$part" ]] || continue
    current="${current}/${part}"
    if [[ -L "$current" ]]; then
      die "Refusing symlink in target path: $current"
    fi
  done
}

ensure_safe_dir() {
  local rel_dir="$1"
  check_no_symlinks "$rel_dir"
  local full="${TARGET_ROOT%/}/${rel_dir}"
  if (( DRY_RUN )); then
    printf '[dry-run] mkdir -p %s\n' "$full"
  else
    mkdir -p "$full"
  fi
}

safe_write_file() {
  local rel_file="$1"
  local mode="$2"
  local rel_dir
  rel_dir="$(dirname -- "$rel_file")"
  ensure_safe_dir "$rel_dir"
  check_no_symlinks "$rel_file"
  local full="${TARGET_ROOT%/}/${rel_file}"
  if (( DRY_RUN )); then
    cat >/dev/null
    printf '[dry-run] write (%s) %s\n' "$mode" "$full"
  else
    local tmp
    tmp="$(mktemp "${full}.tmp.XXXXXX")"
    cat > "$tmp"
    chmod "$mode" "$tmp"
    mv -f "$tmp" "$full"
  fi
}

safe_remove_if_file() {
  local rel_file="$1"
  check_no_symlinks "$rel_file"
  local full="${TARGET_ROOT%/}/${rel_file}"
  if [[ -e "$full" ]]; then
    if (( DRY_RUN )); then
      printf '[dry-run] rm -f %s\n' "$full"
    else
      rm -f "$full"
    fi
  fi
}

USER_HOME_REL="home/${DEMO_USER}"

# 1. TTY1 autologin drop-in (mirrors HorneroOS/qa/guest/autologin.conf)
safe_write_file "etc/systemd/system/getty@tty1.service.d/autologin.conf" 0644 <<EOF
[Service]
ExecStart=
ExecStart=-/sbin/agetty -o '-p -f -- \\u' --noclear --autologin ${DEMO_USER} %I \$TERM
EOF

# 2. Idle lock / DPMS / suspend disabled in shell.json & hypridle.conf
safe_write_file "${USER_HOME_REL}/.config/hornero/shell.json" 0644 <<'EOF'
{
  "general": {
    "idle": {
      "lockBeforeSleep": false,
      "inhibitWhenAudio": false,
      "timeouts": [
        { "timeout": 180, "idleAction": "lock", "enabled": false },
        { "timeout": 300, "idleAction": "dpms off", "returnAction": "dpms on", "enabled": false },
        { "timeout": 600, "idleAction": ["systemctl", "suspend-then-hibernate"], "enabled": false }
      ]
    }
  }
}
EOF

safe_write_file "${USER_HOME_REL}/.config/hypr/hypridle.conf" 0644 <<'EOF'
# HorneroOS Playground demo session: idle listeners disabled so browser and
# local VM visitors are never locked out of the passwordless demo user.
EOF

# 3. VM GPU compatibility hook (applied only in Playground images, never HorneroOS/config)
safe_write_file "etc/environment.d/20-hornero-vm-gpu.conf" 0644 <<'EOF'
# HorneroOS Playground VM GPU defaults (VirGL / virtio-gpu / vmwgfx safe defaults)
AQ_NO_MODIFIERS=1
QSG_RHI_BACKEND=opengl
LIBVA_DRIVER_NAME=virtio_gpu
EOF

safe_write_file "etc/profile.d/20-hornero-vm-gpu.sh" 0755 <<'EOF'
# Detect hypervisor at login and select safe Wayland/Qt6 rendering flags.
if command -v systemd-detect-virt >/dev/null 2>&1; then
  _hornero_virt="$(systemd-detect-virt --vm 2>/dev/null || true)"
  case "$_hornero_virt" in
    oracle)
      export LIBGL_ALWAYS_SOFTWARE=1
      export QT_QUICK_BACKEND=software
      ;;
    kvm|qemu|vmware)
      export AQ_NO_MODIFIERS=1
      export QSG_RHI_BACKEND=opengl
      export LIBVA_DRIVER_NAME=virtio_gpu
      ;;
  esac
  unset _hornero_virt
fi
EOF

# 4. Curated demo workspace + sample project + Music/Notes placeholders
safe_write_file "${USER_HOME_REL}/Workspace/README.md" 0644 <<'EOF'
# HorneroOS Playground Workspace

Welcome to your ephemeral HorneroOS session.

## Quick Shortcuts
- **Super + Return** — Open Kitty terminal
- **Super + D** — Open Hornero App Launcher
- **Super + E** — Open File Manager
- **horneroctl doctor** — Inspect system health and compositor status

## Included Demo Folders
- `sample-project/` — Minimal Python project for testing terminal & editor workflows
- `Music/` — Audio playback check directory
- `Notes/` — Scratchpad markdown notes

> Changes in browser Playground sessions live on a temporary CoW overlay and are discarded when the session ends.
EOF

safe_write_file "${USER_HOME_REL}/Workspace/sample-project/main.py" 0755 <<'EOF'
#!/usr/bin/env python3
"""HorneroOS Playground sample script."""

import os
import platform


def main() -> None:
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "unknown")
    session = os.environ.get("XDG_SESSION_TYPE", "unknown")
    print(f"HorneroOS Playground ({platform.machine()}) — {desktop} / {session}")


if __name__ == "__main__":
    main()
EOF

safe_write_file "${USER_HOME_REL}/Workspace/Music/.keep" 0644 <<'EOF'
Place local audio samples here to verify PipeWire / Opus playback in the Playground.
EOF

safe_write_file "${USER_HOME_REL}/Workspace/Notes/first-flight.md" 0644 <<'EOF'
# First Flight Notes

- Try switching themes in Control Center or via `horneroctl appearance`.
- Test Hornero Presenter Mode during talks: `hornero-presenter on`.
EOF

# 5. Ensure Welcome First Flight is ready (clear stale seen markers if any)
safe_remove_if_file "${USER_HOME_REL}/.local/state/hornero/welcome-seen"
safe_remove_if_file "${USER_HOME_REL}/.config/hornero/welcome-seen"
safe_write_file "${USER_HOME_REL}/.config/hornero/playground-demo.json" 0644 <<'EOF'
{
  "playgroundDemo": true,
  "welcomeFirstFlight": "ready"
}
EOF

printf 'Applied HorneroOS demo overlay for user %s under %s\n' "$DEMO_USER" "$TARGET_ROOT"
