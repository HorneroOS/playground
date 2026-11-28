"""Thread-safe ephemeral session lifecycle, rate limits, and Prometheus metrics."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
import urllib.parse
import urllib.request
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from hornero_playground.config import ALLOWED_EDITIONS, OrchestratorConfig
from hornero_playground.hypervisor import (
    SESSION_ID_RE,
    DryRunHypervisorAdapter,
    HypervisorAdapter,
    QemuKvmAdapter,
    VmHandle,
)

MAX_TRACKED_IP_BUCKETS = 10_000


class OrchestratorError(Exception):
    """Base error mapped to an HTTP status code."""

    status_code = 500
    code = "internal_error"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ValidationError(OrchestratorError):
    status_code = 400
    code = "validation_error"


class InvalidRequestError(ValidationError):
    status_code = 400
    code = "invalid_request"


class UnauthorizedError(OrchestratorError):
    status_code = 401
    code = "unauthorized"


class TurnstileRequiredError(OrchestratorError):
    status_code = 403
    code = "turnstile_failed"


class SessionNotFoundError(OrchestratorError):
    status_code = 404
    code = "session_not_found"


class RateLimitExceededError(OrchestratorError):
    status_code = 429
    code = "rate_limit_exceeded"


class CapacityExceededError(OrchestratorError):
    status_code = 503
    code = "capacity_exceeded"


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def verify_turnstile_remote(secret: str, token: str, remote_ip: str) -> bool:
    """Verify a Cloudflare Turnstile response token against siteverify."""
    body = urllib.parse.urlencode(
        {"secret": secret, "response": token, "remoteip": remote_ip}
    ).encode("utf-8")
    req = urllib.request.Request(
        "https://challenges.cloudflare.com/turnstile/v0/siteverify",
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310
        payload = json.loads(resp.read().decode("utf-8"))
    return bool(payload.get("success"))


@dataclass(slots=True)
class SessionRecord:
    """In-memory state of an active ephemeral VM session."""

    session_id: str
    edition: str
    client_ip: str
    token_hash: str
    created_monotonic: float
    expires_monotonic: float
    last_heartbeat_monotonic: float
    created_at: float
    expires_at: float
    stream_url: str
    backend: str
    capabilities: dict[str, Any]
    handle: VmHandle

    def to_public_dict(self, *, now_monotonic: float) -> dict[str, Any]:
        remaining = max(0, int(self.expires_monotonic - now_monotonic))
        return {
            "session_id": self.session_id,
            "edition": self.edition,
            "created_at": int(self.created_at),
            "expires_at": int(self.expires_at),
            "remaining_seconds": remaining,
            "stream_url": self.stream_url,
            "backend": self.backend,
            "capabilities": dict(self.capabilities),
        }


class SessionManager:
    """Manages ephemeral KVM sessions with strict bounds and token auth."""

    def __init__(
        self,
        config: OrchestratorConfig,
        *,
        hypervisor: HypervisorAdapter | None = None,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        turnstile_verifier: Callable[[str, str, str], bool] = verify_turnstile_remote,
    ) -> None:
        self.config = config
        if hypervisor is not None:
            self.hypervisor = hypervisor
        elif config.dry_run:
            self.hypervisor = DryRunHypervisorAdapter()
        else:
            self.hypervisor = QemuKvmAdapter()
        self._clock = clock
        self._wall_clock = wall_clock
        self._turnstile_verifier = turnstile_verifier
        self._lock = threading.RLock()
        self._sessions: dict[str, SessionRecord] = {}
        self._reserved_slots = 0
        self._shutting_down = False
        self._ip_requests: dict[str, deque[float]] = {}

        # Counters
        self._sessions_created_total = 0
        self._sessions_expired_total = 0
        self._sessions_idle_reaped_total = 0
        self._sessions_terminated_total = 0
        self._rate_limited_total = 0
        self._capacity_rejected_total = 0

    def _capabilities_for_backend(self) -> dict[str, Any]:
        if self.config.streaming_backend == "webrtc":
            return {
                "audio": True,
                "virgl_3d": True,
                "target_fps": 60,
                "clipboard": True,
                "egress_mode": self.config.egress_mode,
            }
        return {
            "audio": False,
            "virgl_3d": False,
            "target_fps": 24,
            "clipboard": True,
            "egress_mode": self.config.egress_mode,
            "caveat": "noVNC fallback has no audio and reduced animation fidelity",
        }

    def _stream_url(self, session_id: str, port: int) -> str:
        base = self.config.stream_public_base_url.rstrip("/")
        if self.config.streaming_backend == "webrtc":
            if base:
                return f"{base}/webrtc/{session_id}"
            return f"/stream/webrtc/{session_id}?port={port}"
        if base:
            return f"{base}/novnc/{session_id}"
        return f"/stream/novnc/{session_id}?port={port}"

    def _resolve_turnstile_secret(self) -> str | None:
        env_name = (self.config.turnstile_secret_env or "").strip()
        if not env_name and not self.config.require_turnstile:
            return None
        if not env_name:
            raise TurnstileRequiredError(
                "Turnstile verification is required but turnstile_secret_env is not configured"
            )
        secret = os.environ.get(env_name, "").strip()
        if not secret:
            raise TurnstileRequiredError(
                f"Turnstile secret environment variable {env_name!r} is missing or empty"
            )
        return secret

    def _verify_turnstile_external(
        self, secret: str, client_ip: str, token: str
    ) -> None:
        try:
            ok = self._turnstile_verifier(secret, token, client_ip)
        except Exception as exc:
            raise TurnstileRequiredError("Turnstile verification request failed") from exc
        if not ok:
            raise TurnstileRequiredError("Invalid Cloudflare Turnstile verification token")

    def _prune_ip_window(self, ip: str, now_mono: float) -> deque[float] | None:
        window = self._ip_requests.get(ip)
        if window is None:
            return None
        cutoff = now_mono - 3600.0
        while window and window[0] <= cutoff:
            window.popleft()
        if not window:
            self._ip_requests.pop(ip, None)
            return None
        return window

    def _prune_all_ip_windows_unlocked(self, now_mono: float) -> None:
        cutoff = now_mono - 3600.0
        for ip in list(self._ip_requests):
            window = self._ip_requests[ip]
            while window and window[0] <= cutoff:
                window.popleft()
            if not window:
                self._ip_requests.pop(ip, None)
        while len(self._ip_requests) > MAX_TRACKED_IP_BUCKETS:
            oldest_ip = next(iter(self._ip_requests))
            self._ip_requests.pop(oldest_ip, None)

    def _reap_unlocked(self, now_mono: float) -> list[str]:
        reaped: list[str] = []
        for sid, rec in list(self._sessions.items()):
            ttl_expired = now_mono >= rec.expires_monotonic
            idle_elapsed = now_mono - rec.last_heartbeat_monotonic
            idle_expired = idle_elapsed >= self.config.idle_timeout_seconds
            if ttl_expired or idle_expired:
                self._sessions.pop(sid, None)
                self.hypervisor.stop_session(rec.handle)
                reaped.append(sid)
                if ttl_expired:
                    self._sessions_expired_total += 1
                else:
                    self._sessions_idle_reaped_total += 1
        self._prune_all_ip_windows_unlocked(now_mono)
        return reaped

    def reap_expired(self) -> list[str]:
        with self._lock:
            return self._reap_unlocked(self._clock())

    def _check_admission_unlocked(self, client_ip: str, now_mono: float) -> None:
        if self._shutting_down:
            raise CapacityExceededError("Orchestrator is shutting down")

        ip_window = self._prune_ip_window(client_ip, now_mono)
        if ip_window is not None and len(ip_window) >= self.config.rate_limit_per_ip_per_hour:
            self._rate_limited_total += 1
            raise RateLimitExceededError(
                "Hourly session rate limit exceeded for this IP address"
            )

        if len(self._sessions) + self._reserved_slots >= self.config.max_sessions:
            self._capacity_rejected_total += 1
            raise CapacityExceededError(
                "All HorneroOS Playground VM slots are currently in use; please retry shortly"
            )

    def create_session(
        self,
        *,
        client_ip: str,
        edition: str = "desktop",
        turnstile_token: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(edition, str) or edition not in ALLOWED_EDITIONS:
            raise ValidationError(
                f"Invalid edition {edition!r}; expected one of: {', '.join(ALLOWED_EDITIONS)}"
            )
        if not client_ip or not isinstance(client_ip, str):
            raise ValidationError("Invalid client IP")
        if turnstile_token is not None and not isinstance(turnstile_token, str):
            raise InvalidRequestError("turnstile_token must be a string")

        turnstile_secret = self._resolve_turnstile_secret()
        cleaned_turnstile: str | None = None
        if turnstile_secret is not None:
            if not turnstile_token or not turnstile_token.strip():
                raise TurnstileRequiredError("Missing Cloudflare Turnstile verification token")
            cleaned_turnstile = turnstile_token.strip()

        # Quick admission pre-check under lock before external Turnstile HTTP I/O.
        with self._lock:
            self._reap_unlocked(self._clock())
            self._check_admission_unlocked(client_ip, self._clock())

        # Perform Turnstile HTTP verification outside self._lock so other API callers do not block.
        if turnstile_secret is not None and cleaned_turnstile is not None:
            self._verify_turnstile_external(turnstile_secret, client_ip, cleaned_turnstile)

        # Atomically reserve a VM slot under lock, then spawn hypervisor outside lock.
        with self._lock:
            now_mono = self._clock()
            self._reap_unlocked(now_mono)
            self._check_admission_unlocked(client_ip, now_mono)
            self._reserved_slots += 1
            session_id = secrets.token_hex(12)
            bearer_token = secrets.token_urlsafe(32)

        try:
            handle = self.hypervisor.start_session(session_id, edition, self.config)
        except Exception:
            with self._lock:
                self._reserved_slots -= 1
            raise

        with self._lock:
            self._reserved_slots -= 1
            if self._shutting_down:
                self.hypervisor.stop_session(handle)
                raise CapacityExceededError("Orchestrator is shutting down")

            now_mono = self._clock()
            now_wall = self._wall_clock()
            expires_mono = now_mono + float(self.config.session_ttl_seconds)
            expires_wall = now_wall + float(self.config.session_ttl_seconds)
            rec = SessionRecord(
                session_id=session_id,
                edition=edition,
                client_ip=client_ip,
                token_hash=_hash_token(bearer_token),
                created_monotonic=now_mono,
                expires_monotonic=expires_mono,
                last_heartbeat_monotonic=now_mono,
                created_at=now_wall,
                expires_at=expires_wall,
                stream_url=self._stream_url(session_id, handle.stream_port),
                backend=self.config.streaming_backend,
                capabilities=self._capabilities_for_backend(),
                handle=handle,
            )
            self._sessions[session_id] = rec
            ip_window = self._prune_ip_window(client_ip, now_mono)
            if ip_window is None:
                ip_window = deque()
                self._ip_requests[client_ip] = ip_window
            ip_window.append(now_mono)
            self._sessions_created_total += 1

            payload = rec.to_public_dict(now_monotonic=now_mono)
            payload["token"] = bearer_token
            payload["ttl_seconds"] = self.config.session_ttl_seconds
            payload["idle_timeout_seconds"] = self.config.idle_timeout_seconds
            return payload

    def _authenticate_unlocked(self, session_id: str, bearer_token: str | None) -> SessionRecord:
        if not SESSION_ID_RE.fullmatch(session_id):
            raise ValidationError("Invalid session identifier format")
        self._reap_unlocked(self._clock())
        rec = self._sessions.get(session_id)
        if rec is None:
            raise SessionNotFoundError("Session not found or expired")
        if not bearer_token:
            raise UnauthorizedError("Missing bearer token")
        provided_hash = _hash_token(bearer_token)
        if not hmac.compare_digest(rec.token_hash, provided_hash):
            raise UnauthorizedError("Invalid session bearer token")
        return rec

    def get_session(self, session_id: str, bearer_token: str | None) -> dict[str, Any]:
        with self._lock:
            now_mono = self._clock()
            rec = self._authenticate_unlocked(session_id, bearer_token)
            return rec.to_public_dict(now_monotonic=now_mono)

    def heartbeat(self, session_id: str, bearer_token: str | None) -> dict[str, Any]:
        with self._lock:
            now_mono = self._clock()
            rec = self._authenticate_unlocked(session_id, bearer_token)
            rec.last_heartbeat_monotonic = now_mono
            data = rec.to_public_dict(now_monotonic=now_mono)
            data["heartbeat_ack"] = True
            return data

    def terminate_session(self, session_id: str, bearer_token: str | None) -> dict[str, Any]:
        with self._lock:
            rec = self._authenticate_unlocked(session_id, bearer_token)
            self._sessions.pop(session_id, None)
            self.hypervisor.stop_session(rec.handle)
            self._sessions_terminated_total += 1
            return {"session_id": session_id, "terminated": True}

    def shutdown_all(self) -> None:
        with self._lock:
            self._shutting_down = True
            for sid, rec in list(self._sessions.items()):
                self._sessions.pop(sid, None)
                self.hypervisor.stop_session(rec.handle)

    def metrics_snapshot(self) -> dict[str, int]:
        with self._lock:
            self._reap_unlocked(self._clock())
            return {
                "active_sessions": len(self._sessions),
                "max_sessions": self.config.max_sessions,
                "sessions_created_total": self._sessions_created_total,
                "sessions_expired_total": self._sessions_expired_total,
                "sessions_idle_reaped_total": self._sessions_idle_reaped_total,
                "sessions_terminated_total": self._sessions_terminated_total,
                "rate_limited_total": self._rate_limited_total,
                "capacity_rejected_total": self._capacity_rejected_total,
            }

    def prometheus_metrics(self) -> str:
        snap = self.metrics_snapshot()
        lines = [
            "# HELP hornero_playground_active_sessions Currently running ephemeral VMs.",
            "# TYPE hornero_playground_active_sessions gauge",
            f"hornero_playground_active_sessions {snap['active_sessions']}",
            "# HELP hornero_playground_max_sessions Configured concurrency cap.",
            "# TYPE hornero_playground_max_sessions gauge",
            f"hornero_playground_max_sessions {snap['max_sessions']}",
            "# HELP hornero_playground_sessions_created_total Total sessions created.",
            "# TYPE hornero_playground_sessions_created_total counter",
            f"hornero_playground_sessions_created_total {snap['sessions_created_total']}",
            "# HELP hornero_playground_sessions_expired_total Sessions reaped on TTL expiry.",
            "# TYPE hornero_playground_sessions_expired_total counter",
            f"hornero_playground_sessions_expired_total {snap['sessions_expired_total']}",
            "# HELP hornero_playground_sessions_idle_reaped_total Sessions reaped on idle timeout.",
            "# TYPE hornero_playground_sessions_idle_reaped_total counter",
            f"hornero_playground_sessions_idle_reaped_total {snap['sessions_idle_reaped_total']}",
            "# HELP hornero_playground_sessions_terminated_total Sessions explicitly terminated.",
            "# TYPE hornero_playground_sessions_terminated_total counter",
            f"hornero_playground_sessions_terminated_total {snap['sessions_terminated_total']}",
            "# HELP hornero_playground_rate_limited_total Requests rejected by per-IP rate limit.",
            "# TYPE hornero_playground_rate_limited_total counter",
            f"hornero_playground_rate_limited_total {snap['rate_limited_total']}",
            "# HELP hornero_playground_capacity_rejected_total Requests rejected by cap.",
            "# TYPE hornero_playground_capacity_rejected_total counter",
            f"hornero_playground_capacity_rejected_total {snap['capacity_rejected_total']}",
        ]
        return "\n".join(lines) + "\n"
