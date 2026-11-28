from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_apply_demo_overlay_seeds_expected_files(tmp_path: Path) -> None:
    script = REPO_ROOT / "demo/apply-demo-overlay.sh"
    target = tmp_path / "guest-root"
    target.mkdir()

    # Pre-seed stale welcome marker to verify cleanup
    stale = target / "home/hornero/.local/state/hornero/welcome-seen"
    stale.parent.mkdir(parents=True)
    stale.write_text("1", encoding="utf-8")

    res = subprocess.run(
        [str(script), "--target-root", str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr

    autologin = (target / "etc/systemd/system/getty@tty1.service.d/autologin.conf").read_text(
        encoding="utf-8"
    )
    assert "--autologin hornero" in autologin

    shell_cfg = json.loads(
        (target / "home/hornero/.config/hornero/shell.json").read_text(encoding="utf-8")
    )
    assert shell_cfg["general"]["idle"]["lockBeforeSleep"] is False
    assert all(t["enabled"] is False for t in shell_cfg["general"]["idle"]["timeouts"])

    gpu_conf = (target / "etc/environment.d/20-hornero-vm-gpu.conf").read_text(encoding="utf-8")
    assert "AQ_NO_MODIFIERS=1" in gpu_conf
    assert (target / "home/hornero/Workspace/README.md").is_file()
    assert (target / "home/hornero/Workspace/sample-project/main.py").is_file()
    assert (target / "home/hornero/Workspace/Music/.keep").is_file()
    assert (target / "home/hornero/Workspace/Notes/first-flight.md").is_file()
    assert not stale.exists()


def test_apply_demo_overlay_refuses_symlink_attack(tmp_path: Path) -> None:
    script = REPO_ROOT / "demo/apply-demo-overlay.sh"
    target = tmp_path / "guest-root"
    outside = tmp_path / "outside-secret"
    outside.mkdir()
    (target / "home/hornero").mkdir(parents=True)
    (target / "home/hornero/Workspace").symlink_to(outside)

    res = subprocess.run(
        [str(script), "--target-root", str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode != 0
    assert "Refusing symlink" in res.stderr
    assert not (outside / "README.md").exists()


def test_hornero_presenter_saves_and_restores_dnd_state(tmp_path: Path) -> None:
    presenter = REPO_ROOT / "demo/hornero-presenter"
    state_dir = tmp_path / "presenter-state"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    qs_log = tmp_path / "qs-calls.log"
    dnd_flag = tmp_path / "dnd-enabled"
    dnd_flag.write_text("true", encoding="utf-8")

    # Mock `qs` binary recording all IPC invocations
    mock_qs = bin_dir / "qs"
    mock_qs.write_text(
        f"""#!/usr/bin/env bash
set -euo pipefail
printf '%s\\n' "$*" >> {str(qs_log)!r}
if [[ "$*" == "ipc call notifs isDndEnabled" ]]; then
  cat {str(dnd_flag)!r}
elif [[ "$*" == "ipc call notifs enableDnd" ]]; then
  printf 'true' > {str(dnd_flag)!r}
elif [[ "$*" == "ipc call notifs disableDnd" ]]; then
  printf 'false' > {str(dnd_flag)!r}
fi
""",
        encoding="utf-8",
    )
    mock_qs.chmod(mock_qs.stat().st_mode | stat.S_IEXEC)

    env = dict(os.environ)
    env["HORNERO_PRESENTER_STATE_DIR"] = str(state_dir)
    env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"

    on_res = subprocess.run(
        [str(presenter), "on"], env=env, capture_output=True, text=True, check=False
    )
    assert on_res.returncode == 0, on_res.stderr
    assert "1280x800" in on_res.stdout
    assert "1920x1080" in on_res.stdout

    status_res = subprocess.run(
        [str(presenter), "status"], env=env, capture_output=True, text=True, check=False
    )
    assert status_res.returncode == 0
    assert "presenter_active=true" in status_res.stdout
    assert "prior_dnd=true" in status_res.stdout

    # Prior DND was true, so `off` must restore enableDnd rather than turning DND off
    off_res = subprocess.run(
        [str(presenter), "off"], env=env, capture_output=True, text=True, check=False
    )
    assert off_res.returncode == 0, off_res.stderr
    assert "restored DND=true" in off_res.stdout

    calls = qs_log.read_text(encoding="utf-8").splitlines()
    assert calls == [
        "ipc call notifs isDndEnabled",
        "ipc call notifs enableDnd",
        "ipc call notifs isDndEnabled",
        "ipc call notifs enableDnd",
    ]


def test_hornero_presenter_dry_run(tmp_path: Path) -> None:
    presenter = REPO_ROOT / "demo/hornero-presenter"
    env = dict(os.environ)
    env["HORNERO_PRESENTER_STATE_DIR"] = str(tmp_path / "state")
    res = subprocess.run(
        [str(presenter), "--dry-run", "on"], env=env, capture_output=True, text=True, check=False
    )
    assert res.returncode == 0, res.stderr
    assert "[dry-run] qs ipc call notifs enableDnd" in res.stdout
