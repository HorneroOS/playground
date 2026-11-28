from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from hornero_playground.config import OrchestratorConfig
from hornero_playground.hypervisor import DryRunHypervisorAdapter
from hornero_playground.lifecycle import (
    ALLOWED_TRANSITIONS,
    InvalidStateTransitionError,
    LifecycleTracker,
    SessionState,
    validate_transition,
)
from hornero_playground.manager import (
    CapacityExceededError,
    ConflictError,
    ServiceDisabledError,
    SessionManager,
    SessionNotFoundError,
)
from hornero_playground.server import PlaygroundHTTPServer


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _request(
    url: str,
    *,
    method: str = "GET",
    body: dict | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], str]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_headers = dict(headers or {})
    if body is not None:
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, dict(resp.headers), resp.read().decode("utf-8")
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers), err.read().decode("utf-8")


def test_12_state_enum_and_validated_transitions() -> None:
    expected = {
        "requested",
        "queued",
        "allocating",
        "booting",
        "ready",
        "active",
        "idle",
        "resetting",
        "expired",
        "terminating",
        "destroyed",
        "failed",
    }
    assert {s.value for s in SessionState} == expected
    assert set(ALLOWED_TRANSITIONS.keys()) == set(SessionState)

    tracker = LifecycleTracker(at=100.0, monotonic=10.0)
    tracker.transition(SessionState.ALLOCATING, at=101.0, monotonic=11.0, reason="alloc")
    tracker.transition(SessionState.BOOTING, at=102.0, monotonic=12.0, reason="boot")
    tracker.transition(SessionState.READY, at=103.0, monotonic=13.0, reason="ready")
    tracker.transition(SessionState.ACTIVE, at=104.0, monotonic=14.0, reason="active")
    tracker.transition(SessionState.RESETTING, at=105.0, monotonic=15.0, reason="reset")
    tracker.transition(SessionState.READY, at=106.0, monotonic=16.0, reason="reset done")
    assert len(tracker.history) == 7
    assert tracker.history[-1].from_state == SessionState.RESETTING
    assert tracker.history[-1].to_state == SessionState.READY

    with pytest.raises(InvalidStateTransitionError):
        validate_transition(SessionState.DESTROYED, SessionState.ACTIVE)
    with pytest.raises(InvalidStateTransitionError):
        validate_transition(SessionState.QUEUED, SessionState.READY)


def test_default_policy_and_env_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = OrchestratorConfig()
    assert cfg.session_ttl_seconds == 1200
    assert cfg.idle_timeout_seconds == 300
    assert cfg.max_queue_size == 10
    assert cfg.disabled is False

    monkeypatch.setenv("HORNERO_PG_DISABLED", "1")
    mgr = SessionManager(
        OrchestratorConfig(
            base_image_path=tmp_path / "base.qcow2",
            overlay_dir=tmp_path / "overlays",
            dry_run=True,
        ),
        hypervisor=DryRunHypervisorAdapter(),
    )
    with pytest.raises(ServiceDisabledError):
        mgr.create_session(client_ip="198.51.100.1", edition="desktop")


def test_capacity_queue_auto_promotion_and_overflow(tmp_path: Path) -> None:
    clk = FakeClock()
    hv = DryRunHypervisorAdapter()
    cfg = OrchestratorConfig(
        max_sessions=1,
        max_queue_size=2,
        session_ttl_seconds=1200,
        idle_timeout_seconds=300,
        rate_limit_per_ip_per_hour=10,
        base_image_path=tmp_path / "base.qcow2",
        overlay_dir=tmp_path / "overlays",
        dry_run=True,
    )
    mgr = SessionManager(
        cfg, hypervisor=hv, clock=clk, wall_clock=lambda: 1_700_000_000.0 + clk.now
    )

    s1 = mgr.create_session(client_ip="198.51.100.1", edition="desktop")
    assert s1["state"] == "active"
    assert s1["queue_position"] is None

    q1 = mgr.create_session(client_ip="198.51.100.2", edition="studio")
    assert q1["state"] == "queued"
    assert q1["queue_position"] == 1
    assert q1["stream_url"] == ""

    q2 = mgr.create_session(client_ip="198.51.100.3", edition="gaming")
    assert q2["state"] == "queued"
    assert q2["queue_position"] == 2

    with pytest.raises(CapacityExceededError):
        mgr.create_session(client_ip="198.51.100.4", edition="desktop")

    # Terminate s1 -> q1 automatically promoted, q2 shifts to position 1
    mgr.terminate_session(s1["session_id"], s1["token"])

    q1_status = mgr.get_session(q1["session_id"], q1["token"])
    assert q1_status["state"] == "active"
    assert q1_status["queue_position"] is None
    assert q1_status["stream_url"].startswith("/stream/webrtc/")
    states_seen = [item["to"] for item in q1_status["state_history"]]
    assert states_seen == ["requested", "queued", "allocating", "booting", "ready", "active"]

    q2_status = mgr.get_session(q2["session_id"], q2["token"])
    assert q2_status["state"] == "queued"
    assert q2_status["queue_position"] == 1

    # Advance past idle timeout -> q1 reaped -> q2 automatically promoted
    clk.advance(305)
    mgr.reap_expired()
    q2_after = mgr.get_session(q2["session_id"], q2["token"])
    assert q2_after["state"] == "active"
    assert q2_after["queue_position"] is None


def test_idempotency_key_and_overlay_reset(tmp_path: Path) -> None:
    clk = FakeClock()
    hv = DryRunHypervisorAdapter()
    cfg = OrchestratorConfig(
        max_sessions=2,
        rate_limit_per_ip_per_hour=2,
        base_image_path=tmp_path / "base.qcow2",
        overlay_dir=tmp_path / "overlays",
        dry_run=True,
    )
    mgr = SessionManager(
        cfg, hypervisor=hv, clock=clk, wall_clock=lambda: 1_700_000_000.0 + clk.now
    )

    first = mgr.create_session(
        client_ip="203.0.113.10",
        edition="desktop",
        display_profile="fhd",
        idempotency_key="req-abc-123",
    )
    replay = mgr.create_session(
        client_ip="203.0.113.10",
        edition="desktop",
        display_profile="fhd",
        idempotency_key="req-abc-123",
    )
    assert replay["session_id"] == first["session_id"]
    assert replay["token"] == first["token"]
    assert replay["idempotent_replay"] is True
    assert len(hv.started) == 1

    with pytest.raises(ConflictError):
        mgr.create_session(
            client_ip="203.0.113.10",
            edition="studio",
            display_profile="fhd",
            idempotency_key="req-abc-123",
        )

    # Reset active session: active -> resetting -> ready
    reset_res = mgr.reset_session(first["session_id"], first["token"])
    assert reset_res["reset"] is True
    assert reset_res["state"] == "ready"
    assert hv.reset_calls == [first["session_id"]]
    transitions = [(t["from"], t["to"]) for t in reset_res["state_history"]]
    assert ("active", "resetting") in transitions
    assert ("resetting", "ready") in transitions

    # Heartbeat transitions ready -> active
    hb = mgr.heartbeat(first["session_id"], first["token"])
    assert hb["state"] == "active"


def test_orphan_recovery_on_startup_and_symlink_safety(tmp_path: Path) -> None:
    overlay_dir = tmp_path / "overlays"
    orphan_a = overlay_dir / "abcdef0123456789"
    orphan_b = overlay_dir / "1234567890abcdef"
    orphan_a.mkdir(parents=True)
    orphan_b.mkdir(parents=True)
    (orphan_a / "disk.qcow2").write_bytes(b"stale")
    (orphan_b / "disk.qcow2").write_bytes(b"stale")

    outside = tmp_path / "outside-keep"
    outside.mkdir()
    (outside / "secret.txt").write_text("preserve", encoding="utf-8")
    (overlay_dir / "deadbeef01234567").symlink_to(outside)

    cfg = OrchestratorConfig(
        base_image_path=tmp_path / "base.qcow2",
        overlay_dir=overlay_dir,
        dry_run=True,
    )
    mgr = SessionManager(cfg, hypervisor=DryRunHypervisorAdapter())
    assert not orphan_a.exists()
    assert not orphan_b.exists()
    assert (outside / "secret.txt").read_text(encoding="utf-8") == "preserve"
    assert mgr.metrics_snapshot()["orphans_reconciled_total"] == 2


def test_http_queue_reset_admin_kill_switch_and_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("HORNERO_PG_ADMIN_TOKEN", raising=False)
    cfg = OrchestratorConfig(
        host="127.0.0.1",
        port=0,
        max_sessions=1,
        max_queue_size=2,
        rate_limit_per_ip_per_hour=10,
        base_image_path=tmp_path / "base.qcow2",
        overlay_dir=tmp_path / "overlays",
        dry_run=True,
    )
    mgr = SessionManager(cfg, hypervisor=DryRunHypervisorAdapter())
    srv = PlaygroundHTTPServer(("127.0.0.1", 0), mgr, cfg)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    try:
        base = f"http://127.0.0.1:{port}"

        # Admin endpoint MUST fail-closed (403) when HORNERO_PG_ADMIN_TOKEN is unset
        status, _, _ = _request(
            f"{base}/api/v1/admin/kill-switch",
            method="POST",
            body={"disabled": True},
        )
        assert status == 403

        # Configure admin token
        monkeypatch.setenv("HORNERO_PG_ADMIN_TOKEN", "super-admin-secret")

        # Missing/wrong admin token -> 401/403
        status, _, _ = _request(
            f"{base}/api/v1/admin/kill-switch",
            method="POST",
            body={"disabled": True},
        )
        assert status == 401
        status, _, _ = _request(
            f"{base}/api/v1/admin/kill-switch",
            method="POST",
            body={"disabled": True},
            headers={"Authorization": "Bearer wrong"},
        )
        assert status == 403

        # Create active session (201) + queued session (202)
        st1, _, b1 = _request(
            f"{base}/api/v1/sessions",
            method="POST",
            body={"edition": "desktop", "display_profile": "fhd"},
            headers={"Idempotency-Key": "http-key-1"},
        )
        assert st1 == 201
        s1 = json.loads(b1)

        # Reset via HTTP
        st_rst, _, b_rst = _request(
            f"{base}/api/v1/sessions/{s1['session_id']}/reset",
            method="POST",
            headers={"Authorization": f"Bearer {s1['token']}"},
        )
        assert st_rst == 200
        assert json.loads(b_rst)["state"] == "ready"

        # Second session gets queued (HTTP 202)
        st2, _, b2 = _request(
            f"{base}/api/v1/sessions",
            method="POST",
            body={"edition": "studio", "display_profile": "hd"},
        )
        assert st2 == 202
        s2 = json.loads(b2)
        assert s2["state"] == "queued"
        assert s2["queue_position"] == 1

        # Public token cannot call admin delete
        st_unauth, _, _ = _request(
            f"{base}/api/v1/admin/sessions/{s1['session_id']}",
            method="DELETE",
            headers={"Authorization": f"Bearer {s1['token']}"},
        )
        assert st_unauth in (401, 403)

        # Admin delete terminates s1 and promotes s2!
        st_adm_del, _, b_adm_del = _request(
            f"{base}/api/v1/admin/sessions/{s1['session_id']}",
            method="DELETE",
            headers={"Authorization": "Bearer super-admin-secret"},
        )
        assert st_adm_del == 200
        assert json.loads(b_adm_del)["admin"] is True

        st_q_check, _, b_q_check = _request(
            f"{base}/api/v1/sessions/{s2['session_id']}",
            headers={"Authorization": f"Bearer {s2['token']}"},
        )
        assert st_q_check == 200
        assert json.loads(b_q_check)["state"] == "active"

        # Enable kill-switch -> terminates active s2 and blocks new launches (503)
        st_ks, _, b_ks = _request(
            f"{base}/api/v1/admin/kill-switch",
            method="POST",
            body={"disabled": True},
            headers={"Authorization": "Bearer super-admin-secret"},
        )
        assert st_ks == 200
        ks_data = json.loads(b_ks)
        assert ks_data["disabled"] is True
        assert s2["session_id"] in ks_data["terminated_sessions"]

        st_new, _, b_new = _request(
            f"{base}/api/v1/sessions",
            method="POST",
            body={"edition": "desktop"},
        )
        assert st_new == 503
        assert json.loads(b_new)["error"] == "playground_disabled"

        with pytest.raises(SessionNotFoundError):
            mgr.get_session(s2["session_id"], s2["token"])

        # Re-enable playground
        st_ks_off, _, _ = _request(
            f"{base}/api/v1/admin/kill-switch",
            method="POST",
            body={"disabled": False},
            headers={"Authorization": "Bearer super-admin-secret"},
        )
        assert st_ks_off == 200
        st_after, _, _ = _request(
            f"{base}/api/v1/sessions",
            method="POST",
            body={"edition": "desktop"},
        )
        assert st_after == 201
    finally:
        srv.shutdown()
        srv.server_close()
