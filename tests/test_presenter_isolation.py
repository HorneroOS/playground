from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from hornero_playground.config import OrchestratorConfig
from hornero_playground.hypervisor import DryRunHypervisorAdapter
from hornero_playground.manager import SessionManager
from hornero_playground.server import PlaygroundHTTPServer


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


def test_presenter_mode_strict_isolation_checkpoints_and_recordings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("HORNERO_PG_PRESENTER_TOKEN", raising=False)
    monkeypatch.setenv("HORNERO_PG_ADMIN_TOKEN", "admin-secret-only")

    cfg = OrchestratorConfig(
        host="127.0.0.1",
        port=0,
        max_sessions=1,
        rate_limit_per_ip_per_hour=5,
        base_image_path=tmp_path / "base.qcow2",
        overlay_dir=tmp_path / "overlays",
        presenter_data_dir=tmp_path / "presenter",
        dry_run=True,
    )
    mgr = SessionManager(cfg, hypervisor=DryRunHypervisorAdapter())
    srv = PlaygroundHTTPServer(("127.0.0.1", 0), mgr, cfg)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    try:
        base = f"http://127.0.0.1:{port}"

        # Fail-closed when HORNERO_PG_PRESENTER_TOKEN is unset
        st, _, _ = _request(
            f"{base}/api/v1/presenter/sessions",
            method="POST",
            body={"edition": "studio"},
        )
        assert st == 403

        monkeypatch.setenv("HORNERO_PG_PRESENTER_TOKEN", "presenter-secret-xyz")

        # Create a normal public session and confirm its token CANNOT access presenter API
        st_pub, _, b_pub = _request(
            f"{base}/api/v1/sessions",
            method="POST",
            body={"edition": "desktop"},
        )
        assert st_pub == 201
        pub_session = json.loads(b_pub)

        for method, path, body in (
            ("POST", "/api/v1/presenter/sessions", {"edition": "studio"}),
            ("GET", "/api/v1/presenter/sessions/0123456789abcdef", None),
            ("GET", "/api/v1/presenter/sessions/0123456789abcdef/recordings", None),
        ):
            st_unauth, _, _ = _request(f"{base}{path}", method=method, body=body)
            assert st_unauth in (401, 403)
            st_pub_tok, _, _ = _request(
                f"{base}{path}",
                method=method,
                body=body,
                headers={"Authorization": f"Bearer {pub_session['token']}"},
            )
            assert st_pub_tok in (401, 403)

        # Presenter creates a private 4K/60fps session with persistent_overlay=True and 4h TTL
        p_headers = {"Authorization": "Bearer presenter-secret-xyz"}
        st_pres, _, b_pres = _request(
            f"{base}/api/v1/presenter/sessions",
            method="POST",
            body={
                "edition": "studio",
                "scenario": "creative-studio",
                "display_profile": "uhd4k",
                "ttl_seconds": 14400,
                "persistent_overlay": True,
                "fps": 60,
            },
            headers=p_headers,
        )
        assert st_pres == 201
        pres = json.loads(b_pres)
        psid = pres["session_id"]
        assert pres["mode"] == "presenter"
        assert pres["resolution"] == {"width": 3840, "height": 2160}
        assert pres["fps"] == 60
        assert pres["ttl_seconds"] == 14400
        assert pres["persistent_overlay"] is True

        # Reject TTL above 14400
        st_bad_ttl, _, _ = _request(
            f"{base}/api/v1/presenter/sessions",
            method="POST",
            body={"ttl_seconds": 20000},
            headers=p_headers,
        )
        assert st_bad_ttl == 400

        # Public endpoints and /healthz NEVER expose presenter sessions
        st_leak, _, _ = _request(
            f"{base}/api/v1/sessions/{psid}",
            headers={"Authorization": f"Bearer {pub_session['token']}"},
        )
        assert st_leak == 404
        _, _, health_body = _request(f"{base}/healthz")
        assert json.loads(health_body)["active_sessions"] == 1

        # Public kill-switch does NOT terminate presenter sessions
        _request(
            f"{base}/api/v1/admin/kill-switch",
            method="POST",
            body={"disabled": True},
            headers={"Authorization": "Bearer admin-secret-only"},
        )
        st_pget, _, b_pget = _request(
            f"{base}/api/v1/presenter/sessions/{psid}",
            headers=p_headers,
        )
        assert st_pget == 200
        assert json.loads(b_pget)["session_id"] == psid

        # Checkpoints save & restore
        st_cp, _, b_cp = _request(
            f"{base}/api/v1/presenter/sessions/{psid}/checkpoints",
            method="POST",
            body={"name": "stage-clean", "notes": "Before opening DAW"},
            headers=p_headers,
        )
        assert st_cp == 201
        assert json.loads(b_cp)["checkpoint"]["name"] == "stage-clean"

        st_rst, _, b_rst = _request(
            f"{base}/api/v1/presenter/sessions/{psid}/checkpoints/stage-clean/restore",
            method="POST",
            body={},
            headers=p_headers,
        )
        assert st_rst == 200
        assert json.loads(b_rst)["restored"] is True

        # Recording start -> stop -> list
        st_rec_start, _, b_rec_start = _request(
            f"{base}/api/v1/presenter/sessions/{psid}/recording/start",
            method="POST",
            body={"profile": "youtube-4k", "fps": 60},
            headers=p_headers,
        )
        assert st_rec_start == 200
        assert json.loads(b_rec_start)["recording"]["profile"] == "youtube-4k"

        st_rec_stop, _, b_rec_stop = _request(
            f"{base}/api/v1/presenter/sessions/{psid}/recording/stop",
            method="POST",
            body={},
            headers=p_headers,
        )
        assert st_rec_stop == 200
        assert json.loads(b_rec_stop)["recording"]["status"] == "completed"

        # Public user cannot read presenter recordings
        st_rec_leak, _, _ = _request(
            f"{base}/api/v1/presenter/sessions/{psid}/recordings",
            headers={"Authorization": f"Bearer {pub_session['token']}"},
        )
        assert st_rec_leak in (401, 403)

        st_recs, _, b_recs = _request(
            f"{base}/api/v1/presenter/sessions/{psid}/recordings",
            headers=p_headers,
        )
        assert st_recs == 200
        assert len(json.loads(b_recs)["recordings"]) == 1

        # Delete presenter session
        st_del, _, b_del = _request(
            f"{base}/api/v1/presenter/sessions/{psid}",
            method="DELETE",
            headers=p_headers,
        )
        assert st_del == 200
        assert json.loads(b_del)["terminated"] is True
    finally:
        srv.shutdown()
        srv.server_close()
