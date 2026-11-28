from __future__ import annotations

from pathlib import Path

import pytest

from hornero_playground.config import OrchestratorConfig
from hornero_playground.hypervisor import DryRunHypervisorAdapter, QemuKvmAdapter
from hornero_playground.manager import (
    CapacityExceededError,
    RateLimitExceededError,
    SessionManager,
    SessionNotFoundError,
    TurnstileRequiredError,
    UnauthorizedError,
    ValidationError,
)


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def make_manager(
    tmp_path: Path,
    *,
    max_sessions: int = 3,
    ttl: int = 900,
    idle: int = 300,
    rate_limit: int = 3,
    turnstile_env: str | None = None,
    clock: FakeClock | None = None,
    verifier=None,
) -> tuple[SessionManager, DryRunHypervisorAdapter, FakeClock]:
    clk = clock or FakeClock()
    hv = DryRunHypervisorAdapter()
    cfg = OrchestratorConfig(
        max_sessions=max_sessions,
        session_ttl_seconds=ttl,
        idle_timeout_seconds=idle,
        rate_limit_per_ip_per_hour=rate_limit,
        base_image_path=tmp_path / "base.qcow2",
        overlay_dir=tmp_path / "overlays",
        turnstile_secret_env=turnstile_env,
        dry_run=True,
    )
    mgr = SessionManager(
        cfg,
        hypervisor=hv,
        clock=clk,
        wall_clock=lambda: 1_700_000_000.0 + clk.now,
        turnstile_verifier=verifier or (lambda _s, _t, _ip: True),
    )
    return mgr, hv, clk


def test_create_get_heartbeat_terminate_lifecycle(tmp_path: Path) -> None:
    mgr, hv, clk = make_manager(tmp_path)
    created = mgr.create_session(client_ip="198.51.100.10", edition="desktop")
    sid = created["session_id"]
    token = created["token"]

    assert created["edition"] == "desktop"
    assert created["backend"] == "webrtc"
    assert created["capabilities"]["audio"] is True
    assert len(hv.started) == 1

    fetched = mgr.get_session(sid, token)
    assert fetched["session_id"] == sid
    assert "token" not in fetched

    clk.advance(100)
    hb = mgr.heartbeat(sid, token)
    assert hb["heartbeat_ack"] is True
    assert hb["remaining_seconds"] == 800

    terminated = mgr.terminate_session(sid, token)
    assert terminated["terminated"] is True
    assert hv.stopped == [sid]

    with pytest.raises(SessionNotFoundError):
        mgr.get_session(sid, token)


def test_edition_and_session_id_validation(tmp_path: Path) -> None:
    mgr, _, _ = make_manager(tmp_path)
    for bad_edition in ("server", "agents", "desktop; rm -rf /", "../etc"):
        with pytest.raises(ValidationError):
            mgr.create_session(client_ip="198.51.100.11", edition=bad_edition)

    for bad_sid in ("../etc/passwd", "not-hex", "abc", "a" * 64):
        with pytest.raises(ValidationError):
            mgr.get_session(bad_sid, "token")


def test_bearer_token_required(tmp_path: Path) -> None:
    mgr, _, _ = make_manager(tmp_path)
    created = mgr.create_session(client_ip="198.51.100.12", edition="studio")
    sid = created["session_id"]

    with pytest.raises(UnauthorizedError):
        mgr.get_session(sid, None)
    with pytest.raises(UnauthorizedError):
        mgr.get_session(sid, "wrong-token")
    with pytest.raises(UnauthorizedError):
        mgr.terminate_session(sid, "wrong-token")


def test_concurrency_cap_and_reap_on_ttl(tmp_path: Path) -> None:
    mgr, hv, clk = make_manager(tmp_path, max_sessions=2, ttl=60, idle=300, rate_limit=10)
    s1 = mgr.create_session(client_ip="198.51.100.1", edition="desktop")
    mgr.create_session(client_ip="198.51.100.2", edition="gaming")

    with pytest.raises(CapacityExceededError):
        mgr.create_session(client_ip="198.51.100.3", edition="studio")

    clk.advance(61)
    reaped = mgr.reap_expired()
    assert len(reaped) == 2
    assert len(hv.stopped) == 2

    # Slot is now free again
    s3 = mgr.create_session(client_ip="198.51.100.3", edition="studio")
    assert s3["session_id"] != s1["session_id"]
    snap = mgr.metrics_snapshot()
    assert snap["sessions_expired_total"] == 2
    assert snap["capacity_rejected_total"] == 1


def test_idle_reaping_and_heartbeat_protection(tmp_path: Path) -> None:
    mgr, hv, clk = make_manager(tmp_path, max_sessions=2, ttl=900, idle=300, rate_limit=10)
    s1 = mgr.create_session(client_ip="198.51.100.1", edition="desktop")
    s2 = mgr.create_session(client_ip="198.51.100.2", edition="desktop")

    clk.advance(200)
    mgr.heartbeat(s1["session_id"], s1["token"])

    clk.advance(110)  # s1: 110s since heartbeat (alive); s2: 310s since heartbeat (idle!)
    reaped = mgr.reap_expired()
    assert reaped == [s2["session_id"]]
    assert hv.stopped == [s2["session_id"]]
    assert mgr.get_session(s1["session_id"], s1["token"])["session_id"] == s1["session_id"]


def test_per_ip_sliding_window_rate_limit(tmp_path: Path) -> None:
    mgr, _, clk = make_manager(tmp_path, max_sessions=10, rate_limit=2)
    s1 = mgr.create_session(client_ip="203.0.113.5", edition="desktop")
    s2 = mgr.create_session(client_ip="203.0.113.5", edition="desktop")
    mgr.terminate_session(s1["session_id"], s1["token"])
    mgr.terminate_session(s2["session_id"], s2["token"])

    with pytest.raises(RateLimitExceededError):
        mgr.create_session(client_ip="203.0.113.5", edition="desktop")

    # Different IP is unaffected
    s3 = mgr.create_session(client_ip="203.0.113.6", edition="desktop")
    assert s3["edition"] == "desktop"

    # After 1 hour window passes, original IP may create again
    clk.advance(3601)
    s4 = mgr.create_session(client_ip="203.0.113.5", edition="desktop")
    assert s4["edition"] == "desktop"


def test_turnstile_enforcement_when_env_configured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEST_TURNSTILE_SECRET", "dummy-secret-value")
    mgr, _, _ = make_manager(
        tmp_path,
        turnstile_env="TEST_TURNSTILE_SECRET",
        verifier=lambda secret, token, _ip: secret == "dummy-secret-value" and token == "valid-tok",
    )

    with pytest.raises(TurnstileRequiredError):
        mgr.create_session(client_ip="198.51.100.9", edition="desktop", turnstile_token=None)

    with pytest.raises(TurnstileRequiredError):
        mgr.create_session(client_ip="198.51.100.9", edition="desktop", turnstile_token="bad-tok")

    created = mgr.create_session(
        client_ip="198.51.100.9", edition="desktop", turnstile_token="valid-tok"
    )
    assert created["edition"] == "desktop"


def test_qemu_argv_uses_qa_cgroup_and_virgl_conventions(tmp_path: Path) -> None:
    cfg = OrchestratorConfig(
        ram_mb=4096,
        vcpus=2,
        egress_mode="restrict",
        base_image_path=tmp_path / "base.qcow2",
        overlay_dir=tmp_path / "overlays",
    )
    adapter = QemuKvmAdapter(use_systemd_scope=True)
    argv = adapter.build_qemu_argv(
        session_id="0123456789abcdef",
        edition="desktop",
        overlay_path=tmp_path / "overlays" / "0123456789abcdef" / "disk.qcow2",
        vars_path=tmp_path / "overlays" / "0123456789abcdef" / "OVMF_VARS.4m.fd",
        qmp_sock=tmp_path / "qmp.sock",
        serial_log=tmp_path / "serial.log",
        stream_port=26000,
        config=cfg,
    )
    joined = " ".join(argv)
    assert "systemd-run" in argv
    assert "MemoryMax=5296M" in argv
    assert "MemorySwapMax=0" in argv
    assert "virtio-vga-gl,id=hxgpu0,xres=1280,yres=800" in argv
    assert "egl-headless,gl=on" in argv
    assert "restrict=on" in joined
    assert "hornero_playground_active_sessions" in make_manager(tmp_path)[0].prometheus_metrics()
