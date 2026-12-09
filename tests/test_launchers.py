from __future__ import annotations

import hashlib
import plistlib
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

SHELL_SCRIPTS = [
    REPO_ROOT / "launchers/qemu/hornero-vm-run.sh",
    REPO_ROOT / "launchers/libvirt/hornero-libvirt-import.sh",
    REPO_ROOT / "launchers/quickemu/quickget-horneroos.snippet.sh",
    REPO_ROOT / "launchers/utm/build-utm-bundle.sh",
    REPO_ROOT / "launchers/virtualbox/hornero-vbox-import.sh",
    REPO_ROOT / "launchers/vmware/hornero-vmware-convert.sh",
    REPO_ROOT / "demo/apply-demo-overlay.sh",
    REPO_ROOT / "demo/hornero-presenter",
    REPO_ROOT / "demo/fixtures/terminal-demos/hornero-tour.sh",
    REPO_ROOT / "infra/bare-metal/deploy-bare-metal.sh",
    REPO_ROOT / "browser/streaming/webrtc/guest-stream-agent.sh",
    REPO_ROOT / "browser/streaming/novnc/start-wayvnc-bridge.sh",
]


@pytest.mark.parametrize("script", SHELL_SCRIPTS, ids=lambda p: str(p.relative_to(REPO_ROOT)))
def test_shell_scripts_syntax_and_executable(script: Path) -> None:
    assert script.is_file()
    res = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr
    if shutil.which("shellcheck"):
        sc = subprocess.run(
            ["shellcheck", str(script)], capture_output=True, text=True, check=False
        )
        assert sc.returncode == 0, sc.stdout + sc.stderr


def test_qemu_launcher_dry_run_and_sha256_verification(tmp_path: Path) -> None:
    script = REPO_ROOT / "launchers/qemu/hornero-vm-run.sh"
    fake_img = tmp_path / "hornero.qcow2"
    fake_img.write_bytes(b"hornero-test-qcow2-payload")
    digest = hashlib.sha256(fake_img.read_bytes()).hexdigest()
    sha_file = tmp_path / "hornero.qcow2.sha256"
    sha_file.write_text(f"{digest}  hornero.qcow2\n", encoding="utf-8")

    res = subprocess.run(
        [
            str(script),
            "--image",
            str(fake_img),
            "--verify-sha256",
            str(sha_file),
            "--ephemeral",
            "--gpu",
            "virgl",
            "--dry-run",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert "qemu-system-x86_64" in res.stdout
    assert "virtio-vga-gl" in res.stdout
    assert "qemu-img create" in res.stdout

    # Mismatch SHA-256 without --dry-run fails cleanly
    bad_sha = tmp_path / "bad.sha256"
    bad_sha.write_text("0" * 64 + "  hornero.qcow2\n", encoding="utf-8")
    bad = subprocess.run(
        [str(script), "--image", str(fake_img), "--verify-sha256", str(bad_sha)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad.returncode != 0
    assert "SHA-256 mismatch" in bad.stderr


def test_qemu_launcher_verify_gpg_dry_run_and_error_handling(tmp_path: Path) -> None:
    script = REPO_ROOT / "launchers/qemu/hornero-vm-run.sh"
    fake_img = tmp_path / "hornero.qcow2"
    fake_img.write_bytes(b"hornero-test-qcow2-payload")
    fake_sig = tmp_path / "hornero.qcow2.sig"
    fake_sig.write_bytes(b"not-a-valid-gpg-sig")

    dry = subprocess.run(
        [
            str(script),
            "--image",
            str(fake_img),
            "--verify-gpg",
            str(fake_sig),
            "--dry-run",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert dry.returncode == 0, dry.stderr
    assert "would verify GPG signature" in dry.stdout

    missing = subprocess.run(
        [str(script), "--image", str(fake_img), "--verify-gpg", str(tmp_path / "missing.sig")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert missing.returncode != 0
    assert "GPG signature file not found" in missing.stderr

    fake_iso = tmp_path / "hornero.iso"
    fake_iso.write_bytes(b"iso")
    ambiguous = subprocess.run(
        [
            str(script),
            "--image",
            str(fake_img),
            "--iso",
            str(fake_iso),
            "--verify-gpg",
            str(fake_sig),
            "--dry-run",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ambiguous.returncode != 0
    assert "single artifact" in ambiguous.stderr


def test_libvirt_import_dry_run_valid_xml(tmp_path: Path) -> None:
    script = REPO_ROOT / "launchers/libvirt/hornero-libvirt-import.sh"
    res = subprocess.run(
        [
            str(script),
            "--name",
            "hornero-test",
            "--image",
            str(tmp_path / "disk.qcow2"),
            "--iso",
            str(tmp_path / "live.iso"),
            "--gpu",
            "virgl",
            "--dry-run",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    root = ET.fromstring(res.stdout)
    assert root.tag == "domain"
    assert root.findtext("name") == "hornero-test"
    accel = root.find("./devices/video/model/acceleration")
    assert accel is not None and accel.attrib.get("accel3d") == "yes"


def test_quickemu_conf_and_quickget_snippet() -> None:
    conf = (REPO_ROOT / "launchers/quickemu/horneroos.conf").read_text(encoding="utf-8")
    for expected in (
        'guest_os="linux"',
        'boot="efi"',
        'gl="on"',
        'ram="4G"',
        'cpu_cores="4"',
        'disk_size="32G"',
    ):
        assert expected in conf

    snippet = (REPO_ROOT / "launchers/quickemu/quickget-horneroos.snippet.sh").read_text(
        encoding="utf-8"
    )
    assert "os_support_horneroos_entry" in snippet
    assert "os_info_horneroos" in snippet
    assert "releases_horneroos" in snippet


def test_utm_bundle_dry_run_valid_plist_and_tcg_warning(tmp_path: Path) -> None:
    script = REPO_ROOT / "launchers/utm/build-utm-bundle.sh"
    res = subprocess.run(
        [
            str(script),
            "--image",
            str(tmp_path / "hornero.qcow2"),
            "--dry-run",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert "TCG" in res.stderr
    plist_start = res.stdout.index("<?xml")
    parsed = plistlib.loads(res.stdout[plist_start:].encode("utf-8"))
    assert parsed["System"]["Architecture"] == "x86_64"
    assert parsed["QEMU"]["UEFIBoot"] is True


def test_virtualbox_disables_3d_and_vmware_enables_svga3d(tmp_path: Path) -> None:
    vbox = REPO_ROOT / "launchers/virtualbox/hornero-vbox-import.sh"
    vbox_res = subprocess.run(
        [str(vbox), "--image", str(tmp_path / "hornero.qcow2"), "--dry-run"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert vbox_res.returncode == 0, vbox_res.stderr
    assert "--accelerate-3d off" in vbox_res.stdout
    assert "--graphicscontroller vmsvga" in vbox_res.stdout
    assert "LIBGL_ALWAYS_SOFTWARE=1" in vbox_res.stderr

    vmw = REPO_ROOT / "launchers/vmware/hornero-vmware-convert.sh"
    vmw_res = subprocess.run(
        [str(vmw), "--image", str(tmp_path / "hornero.qcow2"), "--dry-run"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert vmw_res.returncode == 0, vmw_res.stderr
    assert 'svga.enable3d = "TRUE"' in vmw_res.stdout
    assert "vmwgfx" in vmw_res.stdout


def test_utm_bundle_rejects_path_traversal_name(tmp_path: Path) -> None:
    script = REPO_ROOT / "launchers/utm/build-utm-bundle.sh"
    for bad_name in ("../evil", "../../etc/cron", "foo/bar", ".hidden"):
        res = subprocess.run(
            [
                str(script),
                "--name",
                bad_name,
                "--image",
                str(tmp_path / "hornero.qcow2"),
                "--dry-run",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode != 0
        assert "Invalid --name" in res.stderr


def test_qemu_launcher_ephemeral_cleanup_without_exec_and_verifies_both_image_and_iso(
    tmp_path: Path,
) -> None:
    import os
    import stat

    script = REPO_ROOT / "launchers/qemu/hornero-vm-run.sh"
    assert 'exec "${CMD[@]}"' not in script.read_text(encoding="utf-8")

    fake_img = tmp_path / "hornero.qcow2"
    fake_img.write_bytes(b"img-bytes")
    fake_iso = tmp_path / "hornero.iso"
    fake_iso.write_bytes(b"iso-bytes")

    img_digest = hashlib.sha256(fake_img.read_bytes()).hexdigest()
    sha_file = tmp_path / "SHA256SUMS"
    # Valid image hash, wrong ISO hash -> must fail even when --image is also supplied
    sha_file.write_text(
        f"{img_digest}  hornero.qcow2\n{'0' * 64}  hornero.iso\n",
        encoding="utf-8",
    )
    bad_iso = subprocess.run(
        [
            str(script),
            "--image",
            str(fake_img),
            "--iso",
            str(fake_iso),
            "--verify-sha256",
            str(sha_file),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_iso.returncode != 0
    assert "SHA-256 mismatch" in bad_iso.stderr

    # Fix ISO hash and run with mocked qemu-img & qemu-system-x86_64 to verify cleanup
    iso_digest = hashlib.sha256(fake_iso.read_bytes()).hexdigest()
    sha_file.write_text(
        f"{img_digest}  hornero.qcow2\n{iso_digest}  hornero.iso\n",
        encoding="utf-8",
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool, body in (
        ("qemu-img", "#!/usr/bin/env bash\ntouch \"${@: -1}\"\n"),
        ("qemu-system-x86_64", "#!/usr/bin/env bash\nexit 0\n"),
    ):
        p = bin_dir / tool
        p.write_text(body, encoding="utf-8")
        p.chmod(p.stat().st_mode | stat.S_IEXEC)

    cache_dir = tmp_path / "xdg-cache"
    env = dict(os.environ)
    env["XDG_CACHE_HOME"] = str(cache_dir)
    env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"

    ok = subprocess.run(
        [
            str(script),
            "--image",
            str(fake_img),
            "--iso",
            str(fake_iso),
            "--verify-sha256",
            str(sha_file),
            "--ephemeral",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok.returncode == 0, ok.stderr
    assert list((cache_dir / "hornero-playground").glob("vm-*")) == []


def test_streaming_scripts_hardened_defaults_and_flag_bounds() -> None:
    bridge = REPO_ROOT / "browser/streaming/novnc/start-wayvnc-bridge.sh"
    res = subprocess.run([str(bridge), "--dry-run"], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr
    assert "127.0.0.1:6080" in res.stdout

    unauth_public = subprocess.run(
        [str(bridge), "--listen-host", "0.0.0.0", "--dry-run"],  # noqa: S104
        capture_output=True,
        text=True,
        check=False,
    )
    assert unauth_public.returncode != 0
    assert "Refusing unauthenticated non-loopback" in unauth_public.stderr

    agent = REPO_ROOT / "browser/streaming/webrtc/guest-stream-agent.sh"
    agent_res = subprocess.run(
        [str(agent), "--dry-run"], capture_output=True, text=True, check=False
    )
    assert agent_res.returncode == 0, agent_res.stderr
    assert "signaling=wss://127.0.0.1:8443/ws" in agent_res.stdout
    assert "stun-server=stun://127.0.0.1:3478" in agent_res.stdout

    # Missing flag argument yields clean die message instead of bash unbound variable
    for script, flag in (
        (bridge, "--listen-port"),
        (agent, "--fps"),
        (REPO_ROOT / "launchers/utm/build-utm-bundle.sh", "--name"),
        (REPO_ROOT / "launchers/libvirt/hornero-libvirt-import.sh", "--name"),
        (REPO_ROOT / "launchers/virtualbox/hornero-vbox-import.sh", "--name"),
        (REPO_ROOT / "launchers/vmware/hornero-vmware-convert.sh", "--name"),
    ):
        missing = subprocess.run([str(script), flag], capture_output=True, text=True, check=False)
        assert missing.returncode != 0
        assert "requires" in missing.stderr
        assert "unbound variable" not in missing.stderr
