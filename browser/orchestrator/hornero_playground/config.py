"""Typed configuration for the HorneroOS Playground orchestrator."""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from pathlib import Path

ALLOWED_EDITIONS: tuple[str, ...] = ("desktop", "studio", "gaming")
ALLOWED_EGRESS_MODES: tuple[str, ...] = ("restrict", "filtered")
ALLOWED_BACKENDS: tuple[str, ...] = ("webrtc", "novnc")

DISPLAY_PROFILE_RESOLUTIONS: dict[str, tuple[int, int]] = {
    "hd": (1280, 720),
    "fhd": (1920, 1080),
    "qhd": (2560, 1440),
    "uhd4k": (3840, 2160),
    "ultrawide": (3440, 1440),
    "vertical": (1080, 1920),
    "custom": (1920, 1080),
}
ALLOWED_DISPLAY_PROFILES: tuple[str, ...] = tuple(DISPLAY_PROFILE_RESOLUTIONS.keys())
PUBLIC_DISPLAY_PROFILES: tuple[str, ...] = ("hd", "fhd")


def resolve_display_dimensions(
    display_profile: str,
    *,
    width: int | None = None,
    height: int | None = None,
) -> tuple[int, int]:
    """Validate and return native (width, height) pixels for a display profile."""
    if display_profile not in DISPLAY_PROFILE_RESOLUTIONS:
        raise ValueError(f"Unsupported display_profile: {display_profile!r}")
    if display_profile == "custom":
        w = 1920 if width is None else width
        h = 1080 if height is None else height
        if not isinstance(w, int) or isinstance(w, bool) or not (640 <= w <= 7680):
            raise ValueError("Custom width must be an integer in 640..7680")
        if not isinstance(h, int) or isinstance(h, bool) or not (480 <= h <= 4320):
            raise ValueError("Custom height must be an integer in 480..4320")
        return (w, h)
    if width is not None or height is not None:
        expected_w, expected_h = DISPLAY_PROFILE_RESOLUTIONS[display_profile]
        if (width is not None and width != expected_w) or (
            height is not None and height != expected_h
        ):
            raise ValueError(
                f"Custom width/height only allowed for 'custom' profile, "
                f"not {display_profile!r} ({expected_w}x{expected_h})"
            )
    return DISPLAY_PROFILE_RESOLUTIONS[display_profile]


def _default_static_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "web-client"


@dataclass(frozen=True, slots=True)
class OrchestratorConfig:
    """Runtime configuration for ephemeral HorneroOS KVM browser sessions."""

    max_sessions: int = 8
    session_ttl_seconds: int = 1200
    idle_timeout_seconds: int = 300
    max_queue_size: int = 10
    disabled: bool = False
    rate_limit_per_ip_per_hour: int = 3
    ram_mb: int = 4096
    vcpus: int = 2
    egress_mode: str = "restrict"
    streaming_backend: str = "webrtc"
    turnstile_secret_env: str | None = None
    require_turnstile: bool = False
    base_image_path: Path = Path("/var/lib/hornero/horneroos.qcow2")
    overlay_dir: Path = Path("/var/lib/hornero/overlays")
    presenter_data_dir: Path | None = None
    ovmf_code_path: Path = Path("/usr/share/OVMF/x64/OVMF_CODE.4m.fd")
    ovmf_vars_template: Path = Path("/usr/share/OVMF/x64/OVMF_VARS.4m.fd")
    host: str = "127.0.0.1"
    port: int = 8080
    static_dir: Path = _default_static_dir()
    stream_public_base_url: str = ""
    trust_proxy_headers: bool = False
    trusted_proxy_ips: tuple[str, ...] = ("127.0.0.1", "::1")
    metrics_bearer_token_env: str | None = None
    admin_token_env: str = "HORNERO_PG_ADMIN_TOKEN"  # noqa: S105
    presenter_token_env: str = "HORNERO_PG_PRESENTER_TOKEN"  # noqa: S105
    presenter_max_ttl_seconds: int = 14400
    idempotency_ttl_seconds: int = 1200
    max_concurrent_http_requests: int = 32
    dry_run: bool = False

    def __post_init__(self) -> None:
        if self.max_sessions < 1:
            raise ValueError("max_sessions must be >= 1")
        if self.session_ttl_seconds < 10:
            raise ValueError("session_ttl_seconds must be >= 10")
        if self.idle_timeout_seconds < 5:
            raise ValueError("idle_timeout_seconds must be >= 5")
        if self.max_queue_size < 0:
            raise ValueError("max_queue_size must be >= 0")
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
        if self.presenter_max_ttl_seconds < 60:
            raise ValueError("presenter_max_ttl_seconds must be >= 60")
        if self.idempotency_ttl_seconds < 1:
            raise ValueError("idempotency_ttl_seconds must be >= 1")
        if self.max_concurrent_http_requests < 1:
            raise ValueError("max_concurrent_http_requests must be >= 1")
        for entry in self.trusted_proxy_ips:
            ipaddress.ip_network(entry, strict=False)

    def resolved_presenter_dir(self) -> Path:
        if self.presenter_data_dir is not None:
            return self.presenter_data_dir
        return self.overlay_dir.parent / "presenter"
