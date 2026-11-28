"""Stdlib HTTP server for the HorneroOS Playground orchestrator and web client."""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import threading
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from hornero_playground.config import (
    ALLOWED_BACKENDS,
    ALLOWED_EGRESS_MODES,
    OrchestratorConfig,
)
from hornero_playground.manager import OrchestratorError, SessionManager

MAX_REQUEST_BODY_BYTES = 16 * 1024

SECURITY_HEADERS: dict[str, str] = {
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self'; "
        "img-src 'self' data:; "
        "connect-src 'self' ws: wss:; "
        "frame-ancestors 'none'; "
        "base-uri 'none'; "
        "form-action 'self'"
    ),
}


class PlaygroundHTTPServer(ThreadingHTTPServer):
    """Threading HTTP server hosting the session API and web launcher."""

    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        manager: SessionManager,
        config: OrchestratorConfig,
    ) -> None:
        self.manager = manager
        self.config = config
        self._reaper_stop = threading.Event()
        self._reaper_thread: threading.Thread | None = None
        super().__init__(server_address, PlaygroundRequestHandler)

    def start_reaper(self, interval_seconds: float = 5.0) -> None:
        if self._reaper_thread is not None:
            return

        def _loop() -> None:
            while not self._reaper_stop.wait(interval_seconds):
                self.manager.reap_expired()

        self._reaper_thread = threading.Thread(target=_loop, daemon=True, name="session-reaper")
        self._reaper_thread.start()

    def stop_reaper(self) -> None:
        self._reaper_stop.set()
        if self._reaper_thread is not None:
            self._reaper_thread.join(timeout=2.0)
            self._reaper_thread = None

    def server_close(self) -> None:
        self.stop_reaper()
        self.manager.shutdown_all()
        super().server_close()


class PlaygroundRequestHandler(BaseHTTPRequestHandler):
    """HTTP request handler with strict input validation and security headers."""

    server: PlaygroundHTTPServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_security_headers(self, *, is_api: bool) -> None:
        for key, value in SECURITY_HEADERS.items():
            self.send_header(key, value)
        if is_api:
            self.send_header("Cache-Control", "no-store")

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._send_security_headers(is_api=True)
        self.end_headers()
        self.wfile.write(body)

    def _send_text(self, status: int, text: str, content_type: str) -> None:
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self._send_security_headers(is_api=True)
        self.end_headers()
        self.wfile.write(body)

    def _send_error_json(self, status: int, code: str, message: str) -> None:
        self._send_json(status, {"error": code, "message": message})

    def _client_ip(self) -> str:
        if self.server.config.trust_proxy_headers:
            cf_ip = self.headers.get("CF-Connecting-IP")
            if cf_ip and cf_ip.strip():
                return cf_ip.strip()
            forwarded = self.headers.get("X-Forwarded-For")
            if forwarded and forwarded.strip():
                return forwarded.split(",")[0].strip()
        return self.client_address[0]

    def _bearer_token(self) -> str | None:
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return None
        token = auth[len("Bearer ") :].strip()
        return token or None

    def _read_json_body(self) -> dict[str, Any]:
        raw_len = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise ValueError("Invalid Content-Length header") from exc
        if length < 0 or length > MAX_REQUEST_BODY_BYTES:
            raise ValueError("Request body exceeds maximum size")
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def _serve_static(self, raw_path: str) -> None:
        static_root = self.server.config.static_dir.resolve()
        if not static_root.is_dir():
            self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", "Web client assets missing")
            return

        rel = urllib.parse.unquote(raw_path.lstrip("/"))
        if not rel:
            rel = "index.html"
        if "\x00" in rel:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "bad_path", "Invalid path")
            return

        candidate = (static_root / rel).resolve()
        if (
            not candidate.is_relative_to(static_root)
            or candidate.is_symlink()
            or not candidate.is_file()
        ):
            self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", "Resource not found")
            return

        mime, _ = mimetypes.guess_type(str(candidate))
        content_type = mime or "application/octet-stream"
        if content_type.startswith("text/") or content_type == "application/javascript":
            content_type = f"{content_type}; charset=utf-8"

        data = candidate.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self._send_security_headers(is_api=False)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        path = urllib.parse.urlsplit(self.path).path

        if path == "/healthz":
            snap = self.server.manager.metrics_snapshot()
            self._send_json(
                HTTPStatus.OK,
                {
                    "status": "ok",
                    "active_sessions": snap["active_sessions"],
                    "max_sessions": snap["max_sessions"],
                    "backend": self.server.config.streaming_backend,
                },
            )
            return

        if path == "/metrics":
            self._send_text(
                HTTPStatus.OK,
                self.server.manager.prometheus_metrics(),
                "text/plain; version=0.0.4; charset=utf-8",
            )
            return

        if path.startswith("/api/v1/sessions/"):
            session_id = path[len("/api/v1/sessions/") :].strip("/")
            if "/" in session_id:
                self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", "Unknown endpoint")
                return
            try:
                data = self.server.manager.get_session(session_id, self._bearer_token())
            except OrchestratorError as exc:
                self._send_error_json(exc.status_code, exc.code, exc.message)
                return
            self._send_json(HTTPStatus.OK, data)
            return

        if path.startswith("/api/"):
            self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", "Unknown API endpoint")
            return

        self._serve_static(path)

    def do_POST(self) -> None:  # noqa: N802
        path = urllib.parse.urlsplit(self.path).path

        if path == "/api/v1/sessions":
            try:
                body = self._read_json_body()
            except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                self._send_error_json(HTTPStatus.BAD_REQUEST, "invalid_json", str(exc))
                return

            edition = body.get("edition", "desktop")
            turnstile_token = (
                self.headers.get("CF-Turnstile-Response") or body.get("turnstile_token")
            )
            try:
                created = self.server.manager.create_session(
                    client_ip=self._client_ip(),
                    edition=edition,
                    turnstile_token=turnstile_token,
                )
            except OrchestratorError as exc:
                self._send_error_json(exc.status_code, exc.code, exc.message)
                return
            self._send_json(HTTPStatus.CREATED, created)
            return

        if path.startswith("/api/v1/sessions/") and path.endswith("/heartbeat"):
            inner = path[len("/api/v1/sessions/") : -len("/heartbeat")].strip("/")
            if not inner or "/" in inner:
                self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", "Unknown endpoint")
                return
            try:
                data = self.server.manager.heartbeat(inner, self._bearer_token())
            except OrchestratorError as exc:
                self._send_error_json(exc.status_code, exc.code, exc.message)
                return
            self._send_json(HTTPStatus.OK, data)
            return

        self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", "Unknown endpoint")

    def do_DELETE(self) -> None:  # noqa: N802
        path = urllib.parse.urlsplit(self.path).path
        if path.startswith("/api/v1/sessions/"):
            session_id = path[len("/api/v1/sessions/") :].strip("/")
            if not session_id or "/" in session_id:
                self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", "Unknown endpoint")
                return
            try:
                data = self.server.manager.terminate_session(session_id, self._bearer_token())
            except OrchestratorError as exc:
                self._send_error_json(exc.status_code, exc.code, exc.message)
                return
            self._send_json(HTTPStatus.OK, data)
            return
        self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", "Unknown endpoint")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="HorneroOS Playground session orchestrator")
    parser.add_argument("--host", default=os.environ.get("HORNERO_PG_HOST", "127.0.0.1"))
    parser.add_argument(
        "--port", type=int, default=int(os.environ.get("HORNERO_PG_PORT", "8080"))
    )
    parser.add_argument(
        "--max-sessions",
        type=int,
        default=int(os.environ.get("HORNERO_PG_MAX_SESSIONS", "8")),
    )
    parser.add_argument(
        "--session-ttl",
        type=int,
        default=int(os.environ.get("HORNERO_PG_SESSION_TTL", "900")),
    )
    parser.add_argument(
        "--idle-timeout",
        type=int,
        default=int(os.environ.get("HORNERO_PG_IDLE_TIMEOUT", "300")),
    )
    parser.add_argument(
        "--rate-limit",
        type=int,
        default=int(os.environ.get("HORNERO_PG_RATE_LIMIT", "3")),
    )
    parser.add_argument(
        "--ram-mb",
        type=int,
        default=int(os.environ.get("HORNERO_PG_RAM_MB", "4096")),
    )
    parser.add_argument(
        "--vcpus",
        type=int,
        default=int(os.environ.get("HORNERO_PG_VCPUS", "2")),
    )
    parser.add_argument(
        "--egress-mode",
        choices=ALLOWED_EGRESS_MODES,
        default=os.environ.get("HORNERO_PG_EGRESS_MODE", "restrict"),
    )
    parser.add_argument(
        "--backend",
        choices=ALLOWED_BACKENDS,
        default=os.environ.get("HORNERO_PG_BACKEND", "webrtc"),
    )
    parser.add_argument(
        "--base-image",
        type=Path,
        default=Path(os.environ.get("HORNERO_PG_BASE_IMAGE", "/var/lib/hornero/horneroos.qcow2")),
    )
    parser.add_argument(
        "--overlay-dir",
        type=Path,
        default=Path(os.environ.get("HORNERO_PG_OVERLAY_DIR", "/var/lib/hornero/overlays")),
    )
    parser.add_argument(
        "--turnstile-secret-env",
        default=os.environ.get("HORNERO_PG_TURNSTILE_SECRET_ENV") or None,
    )
    parser.add_argument("--dry-run", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    config = OrchestratorConfig(
        host=args.host,
        port=args.port,
        max_sessions=args.max_sessions,
        session_ttl_seconds=args.session_ttl,
        idle_timeout_seconds=args.idle_timeout,
        rate_limit_per_ip_per_hour=args.rate_limit,
        ram_mb=args.ram_mb,
        vcpus=args.vcpus,
        egress_mode=args.egress_mode,
        streaming_backend=args.backend,
        base_image_path=args.base_image,
        overlay_dir=args.overlay_dir,
        turnstile_secret_env=args.turnstile_secret_env,
        dry_run=args.dry_run,
    )
    manager = SessionManager(config)
    httpd = PlaygroundHTTPServer((config.host, config.port), manager, config)
    httpd.start_reaper()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
