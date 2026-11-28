from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

from hornero_playground.config import OrchestratorConfig
from hornero_playground.hypervisor import DryRunHypervisorAdapter
from hornero_playground.manager import SessionManager
from hornero_playground.server import (
    PlaygroundHTTPServer,
    PlaygroundRequestHandler,
    build_arg_parser,
)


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
        max_queue_size=0,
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


def test_http_hardening_csp_sandbox_chunked_proxy_and_metrics(
    tmp_path: Path, capsys
) -> None:
    import http.client

    assert PlaygroundRequestHandler.timeout == 10
    parser = build_arg_parser()
    parsed = parser.parse_args(
        [
            "--trust-proxy-headers",
            "--trusted-proxy-ips",
            "127.0.0.1,10.0.0.0/8",
            "--stream-public-base-url",
            "https://stream.horneroos.com",
            "--require-turnstile",
        ]
    )
    assert parsed.trust_proxy_headers is True
    assert parsed.stream_public_base_url == "https://stream.horneroos.com"
    assert parsed.require_turnstile is True

    index_html = (
        Path(__file__).resolve().parents[1] / "browser/web-client/index.html"
    ).read_text(encoding="utf-8")
    assert 'sandbox="allow-scripts"' in index_html
    assert "allow-same-origin" not in index_html

    cfg = OrchestratorConfig(
        host="127.0.0.1",
        port=0,
        max_sessions=4,
        rate_limit_per_ip_per_hour=1,
        stream_public_base_url="https://stream.horneroos.com",
        trust_proxy_headers=True,
        trusted_proxy_ips=("10.99.0.1",),  # Intentionally omit 127.0.0.1 to test spoofing block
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
        status, headers, _ = _request(f"{base}/")
        assert status == 200
        csp = headers.get("Content-Security-Policy", "")
        assert "object-src 'none'" in csp
        assert "wss://stream.horneroos.com" in csp
        assert " ws: " not in csp and " wss:;" not in csp

        # Non-string turnstile_token -> clean HTTP 400
        status, _, _ = _request(
            f"{base}/api/v1/sessions",
            method="POST",
            body={"edition": "desktop", "turnstile_token": 123},
        )
        assert status == 400

        # Untrusted peer cannot spoof X-Forwarded-For to bypass per-IP rate limit (1/hr)
        status, _, _ = _request(
            f"{base}/api/v1/sessions",
            method="POST",
            body={"edition": "desktop"},
            headers={"X-Forwarded-For": "198.51.100.1"},
        )
        assert status == 201
        status, _, _ = _request(
            f"{base}/api/v1/sessions",
            method="POST",
            body={"edition": "desktop"},
            headers={"X-Forwarded-For": "198.51.100.2"},
        )
        assert status == 429

        # Proxied /metrics request is rejected when forwarded headers are present
        status, _, _ = _request(
            f"{base}/metrics",
            headers={"X-Forwarded-For": "198.51.100.1"},
        )
        assert status == 403

        # Transfer-Encoding: chunked rejected with 411
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.putrequest("POST", "/api/v1/sessions")
        conn.putheader("Transfer-Encoding", "chunked")
        conn.putheader("Content-Type", "application/json")
        conn.endheaders()
        conn.send(b"2\r\n{}\r\n0\r\n\r\n")
        resp = conn.getresponse()
        assert resp.status == 411
        conn.close()
    finally:
        srv.shutdown()
        srv.server_close()

    stderr_logs = capsys.readouterr().err
    assert '"status":429' in stderr_logs or '"status":411' in stderr_logs
