from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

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


def test_http_api_full_lifecycle_and_security_headers(tmp_path: Path) -> None:
    cfg = OrchestratorConfig(
        host="127.0.0.1",
        port=0,
        max_sessions=2,
        rate_limit_per_ip_per_hour=5,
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

        # Static web client & strict headers
        status, headers, html = _request(f"{base}/")
        assert status == 200
        assert "HorneroOS Playground" in html
        assert headers.get("X-Frame-Options") == "DENY"
        assert headers.get("X-Content-Type-Options") == "nosniff"
        assert headers.get("Referrer-Policy") == "no-referrer"
        assert "frame-ancestors 'none'" in headers.get("Content-Security-Policy", "")

        # Path traversal blocked
        status, _, _ = _request(f"{base}/../../etc/passwd")
        assert status == 404

        # Healthz
        status, _, body = _request(f"{base}/healthz")
        assert status == 200
        assert json.loads(body)["status"] == "ok"

        # Create session
        status, _, body = _request(
            f"{base}/api/v1/sessions", method="POST", body={"edition": "desktop"}
        )
        assert status == 201
        created = json.loads(body)
        sid = created["session_id"]
        token = created["token"]

        # Auth required for GET / heartbeat / DELETE
        status, _, _ = _request(f"{base}/api/v1/sessions/{sid}")
        assert status == 401

        status, _, body = _request(
            f"{base}/api/v1/sessions/{sid}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert status == 200
        assert json.loads(body)["session_id"] == sid

        status, _, body = _request(
            f"{base}/api/v1/sessions/{sid}/heartbeat",
            method="POST",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert status == 200
        assert json.loads(body)["heartbeat_ack"] is True

        # Prometheus metrics
        status, _, metrics = _request(f"{base}/metrics")
        assert status == 200
        assert "hornero_playground_active_sessions 1" in metrics

        # Invalid edition -> 400
        status, _, _ = _request(
            f"{base}/api/v1/sessions", method="POST", body={"edition": "invalid"}
        )
        assert status == 400

        # Capacity cap (second session succeeds, third -> 503)
        status, _, s2_body = _request(
            f"{base}/api/v1/sessions", method="POST", body={"edition": "studio"}
        )
        assert status == 201
        status, _, _ = _request(
            f"{base}/api/v1/sessions", method="POST", body={"edition": "gaming"}
        )
        assert status == 503

        # Delete first session
        status, _, _ = _request(
            f"{base}/api/v1/sessions/{sid}",
            method="DELETE",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert status == 200

        status, _, _ = _request(
            f"{base}/api/v1/sessions/{sid}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert status == 404

        # Clean up s2
        s2 = json.loads(s2_body)
        _request(
            f"{base}/api/v1/sessions/{s2['session_id']}",
            method="DELETE",
            headers={"Authorization": f"Bearer {s2['token']}"},
        )
    finally:
        srv.shutdown()
        srv.server_close()
