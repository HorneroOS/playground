"""Stdlib HTTP server for the HorneroOS Playground orchestrator and web client."""

from __future__ import annotations

import argparse
import hmac
import ipaddress
import json
import mimetypes
import os
import sys
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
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
from hornero_playground.presenter import PresenterManager

MAX_REQUEST_BODY_BYTES = 16 * 1024

BASE_SECURITY_HEADERS: dict[str, str] = {
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


class LengthRequiredError(ValueError):
    """Raised when a request uses chunked Transfer-Encoding instead of Content-Length."""


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _parse_trusted_proxy_ips(raw: str) -> tuple[str, ...]:
    items = [part.strip() for part in raw.split(",") if part.strip()]
    return tuple(items)


def _stream_connect_sources(stream_public_base_url: str) -> list[str]:
    base = stream_public_base_url.strip()
    if not base:
        return []
    parsed = urllib.parse.urlsplit(base)
    if not parsed.netloc:
        return []
    scheme = parsed.scheme.lower()
    if scheme in {"https", "wss"}:
        return [f"https://{parsed.netloc}", f"wss://{parsed.netloc}"]
    if scheme in {"http", "ws"}:
        return [f"http://{parsed.netloc}", f"ws://{parsed.netloc}"]
    return []


def build_csp(config: OrchestratorConfig) -> str:
    connect_sources = ["'self'", *_stream_connect_sources(config.stream_public_base_url)]
    return (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self'; "
        "img-src 'self' data:; "
        "object-src 'none'; "
        f"connect-src {' '.join(connect_sources)}; "
        "frame-ancestors 'none'; "
        "base-uri 'none'; "
        "form-action 'self'"
    )


class PlaygroundHTTPServer(ThreadingHTTPServer):
    """Bounded-concurrency HTTP server hosting the session API and web launcher."""

    daemon_threads = True
    request_queue_size = 64

    def __init__(
        self,
        server_address: tuple[str, int],
        manager: SessionManager,
        config: OrchestratorConfig,
        *,
        presenter_manager: PresenterManager | None = None,
    ) -> None:
        self.manager = manager
        self.presenter_manager = presenter_manager or PresenterManager(
            config, hypervisor=manager.hypervisor
        )
        self.config = config
        self.trusted_proxy_networks = tuple(
            ipaddress.ip_network(entry, strict=False) for entry in config.trusted_proxy_ips
        )
        self.csp_header = build_csp(config)
        self._executor = ThreadPoolExecutor(
            max_workers=config.max_concurrent_http_requests,
            thread_name_prefix="pg-http",
        )
        self._pending_semaphore = threading.BoundedSemaphore(
            config.max_concurrent_http_requests * 2
        )
        self._reaper_stop = threading.Event()
        self._reaper_thread: threading.Thread | None = None
        super().__init__(server_address, PlaygroundRequestHandler)

    def _process_request_and_release(self, request: Any, client_address: Any) -> None:
        try:
            self.process_request_thread(request, client_address)
        finally:
            self._pending_semaphore.release()

    def process_request(self, request: Any, client_address: Any) -> None:
        if not self._pending_semaphore.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            self._executor.submit(self._process_request_and_release, request, client_address)
        except RuntimeError:
            self._pending_semaphore.release()
            self.shutdown_request(request)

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
        self.presenter_manager.shutdown_all()
        super().server_close()
        self._executor.shutdown(wait=True, cancel_futures=True)


class PlaygroundRequestHandler(BaseHTTPRequestHandler):
    """HTTP request handler with strict input validation, isolation, and security headers."""

    server: PlaygroundHTTPServer
    timeout = 10

    def _emit_log(self, level: str, message: str, *, status: int | None = None) -> None:
        entry: dict[str, Any] = {
            "ts": int(time.time()),
            "level": level,
            "client_ip": self._client_ip(),
            "method": getattr(self, "command", None),
            "path": urllib.parse.urlsplit(getattr(self, "path", "")).path,
            "message": message,
        }
        if status is not None:
            entry["status"] = int(status)
        sys.stderr.write(json.dumps(entry, separators=(",", ":")) + "\n")
        sys.stderr.flush()

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        msg = format % args if args else format
        self._emit_log("info", msg)

    def log_error(self, format: str, *args: Any) -> None:  # noqa: A002
        msg = format % args if args else format
        self._emit_log("error", msg)

    def _send_security_headers(self, *, is_api: bool) -> None:
        for key, value in BASE_SECURITY_HEADERS.items():
            self.send_header(key, value)
        self.send_header("Content-Security-Policy", self.server.csp_header)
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
        if int(status) >= 400:
            level = "warn" if int(status) < 500 else "error"
            self._emit_log(level, f"{code}: {message}", status=int(status))
        self._send_json(status, {"error": code, "message": message})

    def _is_trusted_proxy_peer(self) -> bool:
        if not self.server.config.trust_proxy_headers:
            return False
        try:
            peer_ip = ipaddress.ip_address(self.client_address[0])
        except ValueError:
            return False
        return any(peer_ip in net for net in self.server.trusted_proxy_networks)

    def _client_ip(self) -> str:
        peer = self.client_address[0]
        if not self._is_trusted_proxy_peer():
            return peer

        cf_ip = self.headers.get("CF-Connecting-IP")
        if cf_ip and cf_ip.strip():
            try:
                return str(ipaddress.ip_address(cf_ip.strip()))
            except ValueError:
                return peer

        forwarded = self.headers.get("X-Forwarded-For")
        if forwarded and forwarded.strip():
            parsed_hops: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
            for part in forwarded.split(","):
                candidate = part.strip()
                if not candidate:
                    continue
                try:
                    parsed_hops.append(ipaddress.ip_address(candidate))
                except ValueError:
                    return peer
            if parsed_hops:
                for addr in reversed(parsed_hops):
                    if not any(addr in net for net in self.server.trusted_proxy_networks):
                        return str(addr)
                return str(parsed_hops[0])
        return peer

    def _bearer_token(self) -> str | None:
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return None
        token = auth[len("Bearer ") :].strip()
        return token or None

    def _read_json_body(self) -> dict[str, Any]:
        if self.headers.get("Transfer-Encoding") is not None:
            raise LengthRequiredError("Transfer-Encoding is not supported; send Content-Length")

        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            return {}
        raw_len = raw_len.strip()
        if not (raw_len.isascii() and raw_len.isdigit()):
            raise ValueError("Invalid Content-Length header")

        length = int(raw_len)
        if length < 0 or length > MAX_REQUEST_BODY_BYTES:
            raise ValueError("Request body exceeds maximum size")
        if length == 0:
            return {}

        raw = self.rfile.read(length)
        if len(raw) != length:
            raise ValueError("Incomplete request body")

        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def _read_json_or_error(self) -> dict[str, Any] | None:
        try:
            return self._read_json_body()
        except LengthRequiredError as exc:
            self._send_error_json(HTTPStatus.LENGTH_REQUIRED, "length_required", str(exc))
            return None
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "invalid_json", str(exc))
            return None

    def _authorize_env_token(self, env_name: str, *, role: str) -> bool:
        expected = os.environ.get(env_name, "").strip()
        if not expected:
            self._send_error_json(
                HTTPStatus.FORBIDDEN,
                "forbidden",
                f"{role} API disabled: {env_name} is not configured",
            )
            return False
        provided = self._bearer_token()
        if not provided:
            self._send_error_json(
                HTTPStatus.UNAUTHORIZED,
                "unauthorized",
                f"{role} bearer token required",
            )
            return False
        if not hmac.compare_digest(expected, provided):
            self._send_error_json(
                HTTPStatus.FORBIDDEN,
                "forbidden",
                f"Invalid {role.lower()} bearer token",
            )
            return False
        return True

    def _authorize_metrics(self) -> bool:
        token_env = (self.server.config.metrics_bearer_token_env or "").strip()
        if token_env:
            expected = os.environ.get(token_env, "").strip()
            provided = self._bearer_token()
            if not expected or not provided or not hmac.compare_digest(expected, provided):
                self._send_error_json(
                    HTTPStatus.UNAUTHORIZED, "unauthorized", "Valid metrics bearer token required"
                )
                return False
            return True

        try:
            peer = ipaddress.ip_address(self.client_address[0])
        except ValueError:
            peer = None
        has_proxy_hdrs = bool(
            self.headers.get("CF-Connecting-IP") or self.headers.get("X-Forwarded-For")
        )
        if peer is None or not peer.is_loopback or has_proxy_hdrs:
            self._send_error_json(
                HTTPStatus.FORBIDDEN,
                "forbidden",
                "Metrics endpoint requires loopback access or bearer token",
            )
            return False
        return True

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
                    "disabled": bool(snap["disabled"]),
                    "active_sessions": snap["active_sessions"],
                    "queued_sessions": snap["queued_sessions"],
                    "max_sessions": snap["max_sessions"],
                    "backend": self.server.config.streaming_backend,
                },
            )
            return

        if path == "/api/v1/status":
            self._send_json(HTTPStatus.OK, self.server.manager.public_status())
            return

        if path == "/metrics":
            if not self._authorize_metrics():
                return
            self._send_text(
                HTTPStatus.OK,
                self.server.manager.prometheus_metrics(),
                "text/plain; version=0.0.4; charset=utf-8",
            )
            return

        if path.startswith("/api/v1/presenter/"):
            if not self._authorize_env_token(
                self.server.config.presenter_token_env, role="Presenter"
            ):
                return
            parts = [p for p in path[len("/api/v1/presenter/") :].split("/") if p]
            if len(parts) == 2 and parts[0] == "sessions":
                try:
                    data = self.server.presenter_manager.get_session(parts[1])
                except OrchestratorError as exc:
                    self._send_error_json(exc.status_code, exc.code, exc.message)
                    return
                self._send_json(HTTPStatus.OK, data)
                return
            if len(parts) == 3 and parts[0] == "sessions" and parts[2] == "recordings":
                try:
                    data = self.server.presenter_manager.list_recordings(parts[1])
                except OrchestratorError as exc:
                    self._send_error_json(exc.status_code, exc.code, exc.message)
                    return
                self._send_json(HTTPStatus.OK, data)
                return
            self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", "Unknown presenter endpoint")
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

        if path == "/api/v1/admin/kill-switch":
            if not self._authorize_env_token(self.server.config.admin_token_env, role="Admin"):
                return
            body = self._read_json_or_error()
            if body is None:
                return
            disabled = body.get("disabled")
            if not isinstance(disabled, bool):
                self._send_error_json(
                    HTTPStatus.BAD_REQUEST,
                    "validation_error",
                    "'disabled' boolean field is required",
                )
                return
            res = self.server.manager.set_kill_switch(disabled=disabled)
            self._send_json(HTTPStatus.OK, res)
            return

        if path.startswith("/api/v1/presenter/"):
            if not self._authorize_env_token(
                self.server.config.presenter_token_env, role="Presenter"
            ):
                return
            self._handle_presenter_post(path)
            return

        if path == "/api/v1/sessions":
            body = self._read_json_or_error()
            if body is None:
                return

            edition = body.get("edition", "desktop")
            display_profile = body.get("display_profile", "fhd")
            turnstile_token = (
                self.headers.get("CF-Turnstile-Response") or body.get("turnstile_token")
            )
            idempotency_key = self.headers.get("Idempotency-Key")
            try:
                created = self.server.manager.create_session(
                    client_ip=self._client_ip(),
                    edition=edition,
                    display_profile=display_profile,
                    turnstile_token=turnstile_token,
                    idempotency_key=idempotency_key,
                )
            except OrchestratorError as exc:
                self._send_error_json(exc.status_code, exc.code, exc.message)
                return
            status = (
                HTTPStatus.ACCEPTED
                if created.get("state") == "queued"
                else HTTPStatus.CREATED
            )
            self._send_json(status, created)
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

        if path.startswith("/api/v1/sessions/") and path.endswith("/reset"):
            inner = path[len("/api/v1/sessions/") : -len("/reset")].strip("/")
            if not inner or "/" in inner:
                self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", "Unknown endpoint")
                return
            try:
                data = self.server.manager.reset_session(inner, self._bearer_token())
            except OrchestratorError as exc:
                self._send_error_json(exc.status_code, exc.code, exc.message)
                return
            self._send_json(HTTPStatus.OK, data)
            return

        self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", "Unknown endpoint")

    def _handle_presenter_post(self, path: str) -> None:
        parts = [p for p in path[len("/api/v1/presenter/") :].split("/") if p]
        body = self._read_json_or_error()
        if body is None:
            return

        try:
            if parts == ["sessions"]:
                created = self.server.presenter_manager.create_session(
                    edition=body.get("edition", "desktop"),
                    scenario=body.get("scenario"),
                    display_profile=body.get("display_profile", "fhd"),
                    width=body.get("width"),
                    height=body.get("height"),
                    ttl_seconds=body.get("ttl_seconds", 3600),
                    persistent_overlay=body.get("persistent_overlay", False),
                    fps=body.get("fps"),
                )
                self._send_json(HTTPStatus.CREATED, created)
                return

            if len(parts) == 3 and parts[0] == "sessions" and parts[2] == "checkpoints":
                res = self.server.presenter_manager.create_checkpoint(
                    parts[1],
                    name=body.get("name", ""),
                    notes=body.get("notes", ""),
                )
                self._send_json(HTTPStatus.CREATED, res)
                return

            if (
                len(parts) == 5
                and parts[0] == "sessions"
                and parts[2] == "checkpoints"
                and parts[4] == "restore"
            ):
                res = self.server.presenter_manager.restore_checkpoint(parts[1], name=parts[3])
                self._send_json(HTTPStatus.OK, res)
                return

            if (
                len(parts) == 4
                and parts[0] == "sessions"
                and parts[2] == "recording"
                and parts[3] == "start"
            ):
                res = self.server.presenter_manager.start_recording(
                    parts[1],
                    profile=body.get("profile"),
                    fps=body.get("fps"),
                )
                self._send_json(HTTPStatus.OK, res)
                return

            if (
                len(parts) == 4
                and parts[0] == "sessions"
                and parts[2] == "recording"
                and parts[3] == "stop"
            ):
                res = self.server.presenter_manager.stop_recording(parts[1])
                self._send_json(HTTPStatus.OK, res)
                return
        except OrchestratorError as exc:
            self._send_error_json(exc.status_code, exc.code, exc.message)
            return

        self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", "Unknown presenter endpoint")

    def do_DELETE(self) -> None:  # noqa: N802
        path = urllib.parse.urlsplit(self.path).path

        if path.startswith("/api/v1/admin/sessions/"):
            if not self._authorize_env_token(self.server.config.admin_token_env, role="Admin"):
                return
            session_id = path[len("/api/v1/admin/sessions/") :].strip("/")
            if not session_id or "/" in session_id:
                self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", "Unknown endpoint")
                return
            try:
                data = self.server.manager.admin_terminate_session(session_id)
            except OrchestratorError as exc:
                self._send_error_json(exc.status_code, exc.code, exc.message)
                return
            self._send_json(HTTPStatus.OK, data)
            return

        if path.startswith("/api/v1/presenter/sessions/"):
            if not self._authorize_env_token(
                self.server.config.presenter_token_env, role="Presenter"
            ):
                return
            session_id = path[len("/api/v1/presenter/sessions/") :].strip("/")
            if not session_id or "/" in session_id:
                self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", "Unknown endpoint")
                return
            try:
                data = self.server.presenter_manager.delete_session(session_id)
            except OrchestratorError as exc:
                self._send_error_json(exc.status_code, exc.code, exc.message)
                return
            self._send_json(HTTPStatus.OK, data)
            return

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
        default=int(os.environ.get("HORNERO_PG_SESSION_TTL", "1200")),
    )
    parser.add_argument(
        "--idle-timeout",
        type=int,
        default=int(os.environ.get("HORNERO_PG_IDLE_TIMEOUT", "300")),
    )
    parser.add_argument(
        "--max-queue-size",
        type=int,
        default=int(os.environ.get("HORNERO_PG_MAX_QUEUE_SIZE", "10")),
    )
    parser.add_argument(
        "--disabled",
        action="store_true",
        default=_env_bool("HORNERO_PG_DISABLED", False),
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
        "--presenter-data-dir",
        type=Path,
        default=(
            Path(os.environ["HORNERO_PG_PRESENTER_DATA_DIR"])
            if os.environ.get("HORNERO_PG_PRESENTER_DATA_DIR")
            else None
        ),
    )
    parser.add_argument(
        "--turnstile-secret-env",
        default=os.environ.get("HORNERO_PG_TURNSTILE_SECRET_ENV") or None,
    )
    parser.add_argument(
        "--require-turnstile",
        action="store_true",
        default=_env_bool("HORNERO_PG_REQUIRE_TURNSTILE", False),
    )
    parser.add_argument(
        "--stream-public-base-url",
        default=os.environ.get("HORNERO_PG_STREAM_PUBLIC_BASE_URL", ""),
    )
    parser.add_argument(
        "--trust-proxy-headers",
        action="store_true",
        default=_env_bool("HORNERO_PG_TRUST_PROXY_HEADERS", False),
    )
    parser.add_argument(
        "--trusted-proxy-ips",
        default=os.environ.get("HORNERO_PG_TRUSTED_PROXY_IPS", "127.0.0.1,::1"),
    )
    parser.add_argument(
        "--metrics-token-env",
        default=os.environ.get("HORNERO_PG_METRICS_TOKEN_ENV") or None,
    )
    parser.add_argument(
        "--admin-token-env",
        default=os.environ.get("HORNERO_PG_ADMIN_TOKEN_ENV", "HORNERO_PG_ADMIN_TOKEN"),
    )
    parser.add_argument(
        "--presenter-token-env",
        default=os.environ.get("HORNERO_PG_PRESENTER_TOKEN_ENV", "HORNERO_PG_PRESENTER_TOKEN"),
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
        max_queue_size=args.max_queue_size,
        disabled=args.disabled,
        rate_limit_per_ip_per_hour=args.rate_limit,
        ram_mb=args.ram_mb,
        vcpus=args.vcpus,
        egress_mode=args.egress_mode,
        streaming_backend=args.backend,
        base_image_path=args.base_image,
        overlay_dir=args.overlay_dir,
        presenter_data_dir=args.presenter_data_dir,
        turnstile_secret_env=args.turnstile_secret_env,
        require_turnstile=args.require_turnstile,
        stream_public_base_url=args.stream_public_base_url,
        trust_proxy_headers=args.trust_proxy_headers,
        trusted_proxy_ips=_parse_trusted_proxy_ips(args.trusted_proxy_ips),
        metrics_bearer_token_env=args.metrics_token_env,
        admin_token_env=args.admin_token_env,
        presenter_token_env=args.presenter_token_env,
        dry_run=args.dry_run,
    )
    manager = SessionManager(config)
    manager.reconcile_orphans()
    presenter_manager = PresenterManager(config, hypervisor=manager.hypervisor)
    httpd = PlaygroundHTTPServer(
        (config.host, config.port),
        manager,
        config,
        presenter_manager=presenter_manager,
    )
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
