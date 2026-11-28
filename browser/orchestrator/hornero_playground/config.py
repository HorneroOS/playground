"""Typed configuration for the HorneroOS Playground orchestrator."""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from pathlib import Path

ALLOWED_EDITIONS: tuple[str, ...] = ("desktop", "studio", "gaming")
ALLOWED_EGRESS_MODES: tuple[str, ...] = ("restrict", "filtered")
ALLOWED_BACKENDS: tuple[str, ...] = ("webrtc", "novnc")


def _default_static_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "web-client"


@dataclass(frozen=True, slots=True)
class OrchestratorConfig:
    """Runtime configuration for ephemeral HorneroOS KVM browser sessions."""

    max_sessions: int = 8
    session_ttl_seconds: int = 900
    idle_timeout_seconds: int = 300
    rate_limit_per_ip_per_hour: int = 3
    ram_mb: int = 4096
    vcpus: int = 2
    egress_mode: str = "restrict"
    streaming_backend: str = "webrtc"
    turnstile_secret_env: str | None = None
    require_turnstile: bool = False
    base_image_path: Path = Path("/var/lib/hornero/horneroos.qcow2")
    overlay_dir: Path = Path("/var/lib/hornero/overlays")
    ovmf_code_path: Path = Path("/usr/share/OVMF/x64/OVMF_CODE.4m.fd")
    ovmf_vars_template: Path = Path("/usr/share/OVMF/x64/OVMF_VARS.4m.fd")
    host: str = "127.0.0.1"
    port: int = 8080
    static_dir: Path = _default_static_dir()
    stream_public_base_url: str = ""
    trust_proxy_headers: bool = False
    trusted_proxy_ips: tuple[str, ...] = ("127.0.0.1", "::1")
    metrics_bearer_token_env: str | None = None
    max_concurrent_http_requests: int = 32
    dry_run: bool = False

    def __post_init__(self) -> None:
        if self.max_sessions < 1:
            raise ValueError("max_sessions must be >= 1")
        if self.session_ttl_seconds < 10:
            raise ValueError("session_ttl_seconds must be >= 10")
        if self.idle_timeout_seconds < 5:
            raise ValueError("idle_timeout_seconds must be >= 5")
        if self.rate_limit_per_ip_per_hour < 1:
            raise ValueError("rate_limit_per_ip_per_hour must be >= 1")
        if self.ram_mb < 1024:
            raise ValueError("ram_mb must be >= 1024")
        if self.vcpus < 1:
            raise ValueError("vcpus must be >= 1")
        if self.egress_mode not in ALLOWED_EGRESS_MODES:
            raise ValueError(f"Unsupported egress_mode: {self.egress_mode}")
        if self.streaming_backend not in ALLOWED_BACKENDS:
            raise ValueError(f"Unsupported streaming_backend: {self.streaming_backend}")
        if not (0 <= self.port <= 65535):
            raise ValueError("port must be in 0..65535")
        if self.max_concurrent_http_requests < 1:
            raise ValueError("max_concurrent_http_requests must be >= 1")
        for entry in self.trusted_proxy_ips:
            ipaddress.ip_network(entry, strict=False)
