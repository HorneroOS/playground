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

# Strip trailing slashes BEFORE symlink checks so `-L /path/to/symlink/` cannot bypass -L.
while [[ "$TARGET_ROOT" != "/" && "$TARGET_ROOT" == */ ]]; do
  TARGET_ROOT="${TARGET_ROOT%/}"
done

[[ ! -L "$TARGET_ROOT" ]] || die "Refusing symlinked --target-root: $TARGET_ROOT"
[[ -d "$TARGET_ROOT" ]] || die "Target root directory does not exist: $TARGET_ROOT"

# Validate every component of TARGET_ROOT itself and open/write/remove via O_NOFOLLOW dirfd.
python3 - "$TARGET_ROOT" "$DRY_RUN" <<'PY'
import os
import stat
import sys
from pathlib import Path

target_root = sys.argv[1]
dry_run = sys.argv[2] == "1"

abs_root = os.path.abspath(target_root)
if os.path.realpath(abs_root) != abs_root:
    print(f"error: Refusing symlink in --target-root path: {target_root}", file=sys.stderr)
    raise SystemExit(1)

cur_fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
try:
    parts = [p for p in abs_root.split("/") if p]
    accum = ""
    for part in parts:
        accum += "/" + part
        try:
            next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cur_fd)
        except OSError as exc:
            print(f"error: Refusing symlink in --target-root path: {accum} ({exc})", file=sys.stderr)
            raise SystemExit(1) from exc
        os.close(cur_fd)
        cur_fd = next_fd
finally:
    os.close(cur_fd)
PY

safe_write_file() {
  local rel_file="$1"
  local mode="$2"
  local py_write
  py_write="$(cat <<'PY'
import os
import secrets
import stat
import sys

target_root = os.path.abspath(sys.argv[1])
rel_file = sys.argv[2].lstrip("/")
mode = int(sys.argv[3], 8)
dry_run = sys.argv[4] == "1"
content = sys.stdin.buffer.read()

parts = [p for p in rel_file.split("/") if p]
if not parts or any(p in {".", ".."} for p in parts):
    print(f"error: Invalid relative path: {rel_file}", file=sys.stderr)
    raise SystemExit(1)

dir_parts, filename = parts[:-1], parts[-1]


def open_root_fd(path: str) -> int:
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    accum = ""
    for part in [p for p in path.split("/") if p]:
        accum += "/" + part
        try:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
        except OSError as exc:
            os.close(fd)
            print(f"error: Refusing symlink in target path: {accum}", file=sys.stderr)
            raise SystemExit(1) from exc
        os.close(fd)
        fd = nxt
    return fd


cur_fd = open_root_fd(target_root)
try:
    cur_path = target_root
    missing_mode = False
    for part in dir_parts:
        cur_path = f"{cur_path}/{part}"
        if missing_mode:
            continue
        try:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cur_fd)
        except FileNotFoundError:
            if dry_run:
                missing_mode = True
                continue
            try:
                os.mkdir(part, 0o755, dir_fd=cur_fd)
            except FileExistsError:
                pass
            try:
                nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cur_fd)
            except OSError as exc:
                print(f"error: Refusing symlink in target path: {cur_path}", file=sys.stderr)
                raise SystemExit(1) from exc
        except OSError as exc:
            print(f"error: Refusing symlink in target path: {cur_path}", file=sys.stderr)
            raise SystemExit(1) from exc
        os.close(cur_fd)
        cur_fd = nxt

    full_path = f"{target_root}/{rel_file}"
    if not missing_mode:
        try:
            st = os.lstat(filename, dir_fd=cur_fd)
            if stat.S_ISLNK(st.st_mode):
                print(f"error: Refusing symlink in target path: {full_path}", file=sys.stderr)
                raise SystemExit(1)
        except FileNotFoundError:
            pass

    if dry_run:
        print(f"[dry-run] write ({oct(mode)}) {full_path}")
        raise SystemExit(0)

    tmp_name = f".{filename}.tmp.{secrets.token_hex(8)}"
    tmp_fd = os.open(
        tmp_name,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
        mode,
        dir_fd=cur_fd,
    )
    try:
        os.fchmod(tmp_fd, mode)
        view = memoryview(content)
        written = 0
        while written < len(view):
            written += os.write(tmp_fd, view[written:])
    except Exception:
        os.close(tmp_fd)
        try:
            os.unlink(tmp_name, dir_fd=cur_fd)
        except OSError:
            pass
        raise
    os.close(tmp_fd)
    os.replace(tmp_name, filename, src_dir_fd=cur_fd, dst_dir_fd=cur_fd)
finally:
    os.close(cur_fd)
PY
)"
  python3 -c "$py_write" "$TARGET_ROOT" "$rel_file" "$mode" "$DRY_RUN"
}

safe_remove_if_file() {
  local rel_file="$1"
  python3 - "$TARGET_ROOT" "$rel_file" "$DRY_RUN" <<'PY'
import os
import stat
import sys

target_root = os.path.abspath(sys.argv[1])
rel_file = sys.argv[2].lstrip("/")
dry_run = sys.argv[3] == "1"

parts = [p for p in rel_file.split("/") if p]
if not parts or any(p in {".", ".."} for p in parts):
    print(f"error: Invalid relative path: {rel_file}", file=sys.stderr)
    raise SystemExit(1)

dir_parts, filename = parts[:-1], parts[-1]

cur_fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
try:
    accum = ""
    for part in [p for p in target_root.split("/") if p]:
        accum += "/" + part
        try:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cur_fd)
        except OSError as exc:
            print(f"error: Refusing symlink in target path: {accum}", file=sys.stderr)
            raise SystemExit(1) from exc
        os.close(cur_fd)
        cur_fd = nxt

    cur_path = target_root
    for part in dir_parts:
        cur_path = f"{cur_path}/{part}"
        try:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cur_fd)
        except FileNotFoundError:
            raise SystemExit(0)
        except OSError as exc:
            print(f"error: Refusing symlink in target path: {cur_path}", file=sys.stderr)
            raise SystemExit(1) from exc
        os.close(cur_fd)
        cur_fd = nxt

    full_path = f"{target_root}/{rel_file}"
    try:
        st = os.lstat(filename, dir_fd=cur_fd)
    except FileNotFoundError:
        raise SystemExit(0)

    if stat.S_ISLNK(st.st_mode):
        print(f"error: Refusing symlink in target path: {full_path}", file=sys.stderr)
        raise SystemExit(1)

    if stat.S_ISREG(st.st_mode):
        if dry_run:
            print(f"[dry-run] rm -f {full_path}")
        else:
            os.unlink(filename, dir_fd=cur_fd)
finally:
    os.close(cur_fd)
PY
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
