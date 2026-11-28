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
