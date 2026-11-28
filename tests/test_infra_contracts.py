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

        extra = ""
        tpl = tf_dir / "cloud-init.yaml.tftpl"
        if tpl.is_file():
            extra = tpl.read_text(encoding="utf-8")
        full = combined + extra
        for required in (
            "169.254.169.254",
            "169.254.0.0/16",
            "100.64.0.0/10",
            "10.0.0.0/8",
            "172.16.0.0/12",
            "192.168.0.0/16",
            "fe80::/10",
            "fc00::/7",
            "587",
            "chain output",
            "chain forward",
            "/etc/nftables.conf",
            "systemctl enable --now nftables",
        ):
            assert required in full, f"Missing {required!r} in {tf_dir}"

    hetzner_cloud_init = (REPO_ROOT / "infra/terraform/hetzner/cloud-init.yaml.tftpl").read_text(
        encoding="utf-8"
    )
    assert "chain input" in hetzner_cloud_init
    assert "policy drop;" in hetzner_cloud_init
    assert "PasswordAuthentication no" in hetzner_cloud_init
    assert "PermitRootLogin no" in hetzner_cloud_init
    assert "KbdInteractiveAuthentication no" in hetzner_cloud_init

    hetzner_vars = (REPO_ROOT / "infra/terraform/hetzner/variables.tf").read_text(encoding="utf-8")
    assert "0.0.0.0/0" in hetzner_vars and "::/0" in hetzner_vars

    gcp_main = (REPO_ROOT / "infra/terraform/gcp-nested-kvm/main.tf").read_text(encoding="utf-8")
    assert "enable_nested_virtualization = true" in gcp_main
    assert 'block-project-ssh-keys = "TRUE"' in gcp_main
    assert 'serial-port-enable     = "FALSE"' in gcp_main
    assert "metadata_startup_script" in gcp_main

    gcp_vars = (REPO_ROOT / "infra/terraform/gcp-nested-kvm/variables.tf").read_text(
        encoding="utf-8"
    )
    assert "0.0.0.0/0" in gcp_vars and "::/0" in gcp_vars


def test_streaming_compose_and_dockerfile_hardened() -> None:
    compose = (REPO_ROOT / "browser/streaming/docker-compose.yml").read_text(encoding="utf-8")
    assert "python:3.12-slim@sha256:" in compose
    assert "coturn/coturn:4.6.2-alpine@sha256:" in compose
    assert "../..:/app" not in compose
    assert "../orchestrator:/app/browser/orchestrator:ro" in compose
    assert "../web-client:/app/browser/web-client:ro" in compose
    assert "--no-loopback-peers" in compose
    assert "--denied-peer-ip=0.0.0.0-0.255.255.255" in compose
    assert "--denied-peer-ip=100.64.0.0-100.127.255.255" in compose
    assert "--denied-peer-ip=::1" in compose
    assert "--denied-peer-ip=fe80::" in compose
    assert "--denied-peer-ip=fc00::" in compose
    assert "--static-auth-secret=" not in compose

    dockerfile = (REPO_ROOT / "browser/streaming/novnc/Dockerfile").read_text(encoding="utf-8")
    assert "FROM alpine:3.20@sha256:" in dockerfile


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
