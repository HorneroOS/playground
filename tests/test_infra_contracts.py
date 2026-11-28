from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TF_DIRS = [
    REPO_ROOT / "infra/terraform/hetzner",
    REPO_ROOT / "infra/terraform/gcp-nested-kvm",
]


def test_terraform_files_balanced_and_hardened() -> None:
    for tf_dir in TF_DIRS:
        tf_files = sorted(tf_dir.glob("*.tf"))
        assert tf_files, f"No .tf files in {tf_dir}"
        combined = ""
        for tf in tf_files:
            text = tf.read_text(encoding="utf-8")
            assert text.count("{") == text.count("}"), f"Unbalanced braces in {tf}"
            combined += text + "\n"

        # Verify IMDS, RFC1918, and SMTP abuse guards exist in each infra module
        extra = ""
        tpl = tf_dir / "cloud-init.yaml.tftpl"
        if tpl.is_file():
            extra = tpl.read_text(encoding="utf-8")
        full = combined + extra
        assert "169.254.169.254" in full
        assert "10.0.0.0/8" in full
        assert "172.16.0.0/12" in full
        assert "192.168.0.0/16" in full
        assert "587" in full

    gcp_main = (REPO_ROOT / "infra/terraform/gcp-nested-kvm/main.tf").read_text(encoding="utf-8")
    assert "enable_nested_virtualization = true" in gcp_main


def test_terraform_fmt_if_installed() -> None:
    tf_bin = shutil.which("terraform") or shutil.which("tofu")
    if not tf_bin:
        return
    res = subprocess.run(
        [tf_bin, "fmt", "-check", "-recursive", str(REPO_ROOT / "infra/terraform")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr
