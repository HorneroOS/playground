from __future__ import annotations

from pathlib import Path

import pytest

from hornero_playground.config import OrchestratorConfig
from hornero_playground.hypervisor import DryRunHypervisorAdapter, QemuKvmAdapter
from hornero_playground.manager import (
    CapacityExceededError,
    InvalidRequestError,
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
    max_queue_size: int = 10,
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
        max_queue_size=max_queue_size,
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
    mgr, hv, clk = make_manager(
        tmp_path, max_sessions=2, max_queue_size=0, ttl=60, idle=300, rate_limit=10
    )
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


def test_turnstile_non_string_and_fail_closed_behavior(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MISSING_TURNSTILE_SECRET", raising=False)
    mgr_missing, _, _ = make_manager(tmp_path, turnstile_env="MISSING_TURNSTILE_SECRET")
    with pytest.raises(TurnstileRequiredError):
        mgr_missing.create_session(
            client_ip="198.51.100.9", edition="desktop", turnstile_token="tok"
        )

    cfg_req = OrchestratorConfig(
        base_image_path=tmp_path / "base.qcow2",
        overlay_dir=tmp_path / "overlays",
        require_turnstile=True,
        dry_run=True,
    )
    mgr_req = SessionManager(cfg_req, hypervisor=DryRunHypervisorAdapter())
    with pytest.raises(TurnstileRequiredError):
        mgr_req.create_session(client_ip="198.51.100.9", edition="desktop", turnstile_token="tok")

    monkeypatch.setenv("TEST_TURNSTILE_SECRET", "dummy-secret")
    mgr, _, _ = make_manager(tmp_path, turnstile_env="TEST_TURNSTILE_SECRET")
    with pytest.raises(InvalidRequestError):
        mgr.create_session(
            client_ip="198.51.100.9",
            edition="desktop",
            turnstile_token=123,  # type: ignore[arg-type]
        )


def test_lock_released_during_turnstile_and_hypervisor_spawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    monkeypatch.setenv("TEST_TURNSTILE_SECRET", "dummy-secret")
    entered = threading.Event()
    release = threading.Event()

    def slow_verifier(_secret: str, _token: str, _ip: str) -> bool:
        entered.set()
        assert release.wait(timeout=3)
        return True

    mgr, _, _ = make_manager(
        tmp_path,
        turnstile_env="TEST_TURNSTILE_SECRET",
        verifier=slow_verifier,
    )
    out: dict = {}

    def _worker() -> None:
        out["session"] = mgr.create_session(
            client_ip="198.51.100.20", edition="desktop", turnstile_token="ok"
        )

    t = threading.Thread(target=_worker)
    t.start()
    try:
        assert entered.wait(timeout=2)
        # Lock must NOT be held while Turnstile I/O is blocked
        snap = mgr.metrics_snapshot()
        assert snap["active_sessions"] == 0
    finally:
        release.set()
        t.join(timeout=3)
    assert out["session"]["edition"] == "desktop"


def test_ip_rate_limit_buckets_pruned_when_expired(tmp_path: Path) -> None:
    mgr, _, clk = make_manager(tmp_path, max_sessions=5, rate_limit=2)
    s1 = mgr.create_session(client_ip="203.0.113.50", edition="desktop")
    mgr.terminate_session(s1["session_id"], s1["token"])
    assert "203.0.113.50" in mgr._ip_requests
    clk.advance(3601)
    mgr.reap_expired()
    assert "203.0.113.50" not in mgr._ip_requests


def test_hypervisor_cleanup_on_start_error_and_filtered_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import subprocess

    base_img = tmp_path / "base.qcow2"
    base_img.write_bytes(b"qcow2")
    overlay_dir = tmp_path / "overlays"
    cfg = OrchestratorConfig(
        egress_mode="filtered",
        base_image_path=base_img,
        overlay_dir=overlay_dir,
    )
    adapter = QemuKvmAdapter(use_systemd_scope=False)
    argv = adapter.build_qemu_argv(
        session_id="0123456789abcdef",
        edition="desktop",
        overlay_path=overlay_dir / "0123456789abcdef" / "disk.qcow2",
        vars_path=None,
        qmp_sock=tmp_path / "qmp.sock",
        serial_log=tmp_path / "serial.log",
        stream_port=26001,
        config=cfg,
    )
    assert "guestfwd=tcp:10.0.2.2:8080-cmd:/bin/false" in " ".join(argv)
    assert "guestfwd=tcp:10.0.2.2:6080-cmd:/bin/false" in " ".join(argv)
    assert "egress_mode='filtered'" in caplog.text

    def boom(*_args, **_kwargs):
        raise subprocess.CalledProcessError(1, ["qemu-img"])

    monkeypatch.setattr(subprocess, "run", boom)
    with pytest.raises(subprocess.CalledProcessError):
        adapter.start_session("0123456789abcdef", "desktop", cfg)
    assert not (overlay_dir / "0123456789abcdef").exists()
