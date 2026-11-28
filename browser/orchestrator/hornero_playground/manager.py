"""Thread-safe ephemeral session lifecycle, queue, idempotency, and Prometheus metrics."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import urllib.parse
import urllib.request
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from hornero_playground.config import (
    ALLOWED_EDITIONS,
    PUBLIC_DISPLAY_PROFILES,
    OrchestratorConfig,
    resolve_display_dimensions,
)
from hornero_playground.hypervisor import (
    SESSION_ID_RE,
    DryRunHypervisorAdapter,
    HypervisorAdapter,
    QemuKvmAdapter,
    VmHandle,
    reconcile_orphan_overlays,
)
from hornero_playground.lifecycle import (
    LifecycleTracker,
    SessionState,
)

MAX_TRACKED_IP_BUCKETS = 10_000
IDEMPOTENCY_KEY_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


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


class ForbiddenError(OrchestratorError):
    status_code = 403
    code = "forbidden"


class TurnstileRequiredError(OrchestratorError):
    status_code = 403
    code = "turnstile_failed"


class SessionNotFoundError(OrchestratorError):
    status_code = 404
    code = "session_not_found"


class ConflictError(OrchestratorError):
    status_code = 409
    code = "conflict"


class RateLimitExceededError(OrchestratorError):
    status_code = 429
    code = "rate_limit_exceeded"


class CapacityExceededError(OrchestratorError):
    status_code = 503
    code = "capacity_exceeded"


class ServiceDisabledError(OrchestratorError):
    status_code = 503
    code = "playground_disabled"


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
    """In-memory state of a public ephemeral or queued VM session."""

    session_id: str
    edition: str
    display_profile: str
    display_resolution: tuple[int, int]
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
    lifecycle: LifecycleTracker
    handle: VmHandle | None = None

    def to_public_dict(
        self, *, now_monotonic: float, queue_position: int | None = None
    ) -> dict[str, Any]:
        remaining = (
            0
            if self.lifecycle.state == SessionState.QUEUED
            else max(0, int(self.expires_monotonic - now_monotonic))
        )
        width, height = self.display_resolution
        return {
            "session_id": self.session_id,
            "edition": self.edition,
            "state": self.lifecycle.state.value,
            "display_profile": self.display_profile,
            "resolution": {"width": width, "height": height},
            "queue_position": queue_position,
            "created_at": int(self.created_at),
            "expires_at": int(self.expires_at),
            "remaining_seconds": remaining,
            "stream_url": self.stream_url,
            "backend": self.backend,
            "capabilities": dict(self.capabilities),
            "state_history": self.lifecycle.history_dicts(),
        }


@dataclass(slots=True)
class _IdempotencyEntry:
    created_monotonic: float
    expires_monotonic: float
    client_ip: str
    edition: str
    display_profile: str
    session_id: str
    token: str


class SessionManager:
    """Manages ephemeral KVM sessions with 12-state lifecycle, queue, and admin kill-switch."""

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
        self._queue: deque[SessionRecord] = deque()
        self._queued_by_id: dict[str, SessionRecord] = {}
        self._reserved_slots = 0
        self._reserved_ids: set[str] = set()
        self._shutting_down = False
        self._disabled = bool(
            config.disabled
            or os.environ.get("HORNERO_PG_DISABLED", "").strip().lower()
            in {"1", "true", "yes", "on"}
        )
        self._ip_requests: dict[str, deque[float]] = {}
        self._idempotency: dict[tuple[str, str], _IdempotencyEntry] = {}

        # Counters
        self._sessions_created_total = 0
        self._sessions_queued_total = 0
        self._sessions_promoted_total = 0
        self._sessions_reset_total = 0
        self._sessions_expired_total = 0
        self._sessions_idle_reaped_total = 0
        self._sessions_terminated_total = 0
        self._orphans_reconciled_total = 0
        self._rate_limited_total = 0
        self._capacity_rejected_total = 0

        if config.overlay_dir.exists():
            self.reconcile_orphans()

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

    def _prune_idempotency_unlocked(self, now_mono: float) -> None:
        for key in list(self._idempotency):
            if now_mono >= self._idempotency[key].expires_monotonic:
                self._idempotency.pop(key, None)

    def _queue_position_unlocked(self, session_id: str) -> int | None:
        for idx, rec in enumerate(self._queue, start=1):
            if rec.session_id == session_id:
                return idx
        return None

    def _reap_unlocked(self, now_mono: float) -> list[str]:
        now_wall = self._wall_clock()
        reaped: list[str] = []
        for sid, rec in list(self._sessions.items()):
            ttl_expired = now_mono >= rec.expires_monotonic
            idle_elapsed = now_mono - rec.last_heartbeat_monotonic
            idle_expired = idle_elapsed >= self.config.idle_timeout_seconds
            if ttl_expired or idle_expired:
                rec.lifecycle.transition(
                    SessionState.EXPIRED,
                    at=now_wall,
                    monotonic=now_mono,
                    reason="ttl_expired" if ttl_expired else "idle_timeout",
                )
                rec.lifecycle.transition(
                    SessionState.TERMINATING,
                    at=now_wall,
                    monotonic=now_mono,
                    reason="reaping expired session",
                )
                self._sessions.pop(sid, None)
                if rec.handle is not None:
                    self.hypervisor.stop_session(rec.handle)
                rec.lifecycle.transition(
                    SessionState.DESTROYED,
                    at=now_wall,
                    monotonic=now_mono,
                    reason="overlay destroyed",
                )
                reaped.append(sid)
                if ttl_expired:
                    self._sessions_expired_total += 1
                else:
                    self._sessions_idle_reaped_total += 1
            elif (
                rec.lifecycle.state == SessionState.ACTIVE
                and idle_elapsed >= self.config.idle_timeout_seconds * 0.5
            ):
                rec.lifecycle.transition(
                    SessionState.IDLE,
                    at=now_wall,
                    monotonic=now_mono,
                    reason="no recent heartbeat",
                )

        # Also expire queued items that exceeded TTL while waiting
        for rec in list(self._queue):
            if now_mono >= rec.expires_monotonic:
                self._queue.remove(rec)
                self._queued_by_id.pop(rec.session_id, None)
                rec.lifecycle.transition(
                    SessionState.EXPIRED,
                    at=now_wall,
                    monotonic=now_mono,
                    reason="queue_ttl_expired",
                )
                rec.lifecycle.transition(
                    SessionState.DESTROYED,
                    at=now_wall,
                    monotonic=now_mono,
                    reason="queue entry cleaned",
                )
                reaped.append(rec.session_id)
                self._sessions_expired_total += 1

        self._prune_all_ip_windows_unlocked(now_mono)
        self._prune_idempotency_unlocked(now_mono)
        return reaped

    def _promote_from_queue(self) -> list[str]:
        """Promote queued sessions into free slots without holding lock during VM spawn."""
        promoted: list[str] = []
        while True:
            with self._lock:
                if self._shutting_down or self._disabled:
                    break
                if len(self._sessions) + self._reserved_slots >= self.config.max_sessions:
                    break
                if not self._queue:
                    break
                rec = self._queue.popleft()
                self._queued_by_id.pop(rec.session_id, None)
                self._reserved_slots += 1
                self._reserved_ids.add(rec.session_id)
                now_mono = self._clock()
                now_wall = self._wall_clock()
                rec.lifecycle.transition(
                    SessionState.ALLOCATING,
                    at=now_wall,
                    monotonic=now_mono,
                    reason="slot available; promoting from queue",
                )

            try:
                handle = self.hypervisor.start_session(
                    rec.session_id,
                    rec.edition,
                    self.config,
                    display_resolution=rec.display_resolution,
                )
            except Exception:
                with self._lock:
                    self._reserved_slots -= 1
                    self._reserved_ids.discard(rec.session_id)
                    fail_mono = self._clock()
                    fail_wall = self._wall_clock()
                    rec.lifecycle.transition(
                        SessionState.FAILED,
                        at=fail_wall,
                        monotonic=fail_mono,
                        reason="hypervisor start failed during queue promotion",
                    )
                continue

            with self._lock:
                self._reserved_slots -= 1
                self._reserved_ids.discard(rec.session_id)
                done_mono = self._clock()
                done_wall = self._wall_clock()
                if self._shutting_down or self._disabled:
                    self.hypervisor.stop_session(handle)
                    rec.lifecycle.transition(
                        SessionState.TERMINATING,
                        at=done_wall,
                        monotonic=done_mono,
                        reason="orchestrator disabled or shutting down",
                    )
                    rec.lifecycle.transition(
                        SessionState.DESTROYED,
                        at=done_wall,
                        monotonic=done_mono,
                        reason="aborted during promotion",
                    )
                    break

                rec.handle = handle
                rec.stream_url = self._stream_url(rec.session_id, handle.stream_port)
                rec.created_monotonic = done_mono
                rec.expires_monotonic = done_mono + float(self.config.session_ttl_seconds)
                rec.last_heartbeat_monotonic = done_mono
                rec.created_at = done_wall
                rec.expires_at = done_wall + float(self.config.session_ttl_seconds)
                rec.lifecycle.transition(
                    SessionState.BOOTING,
                    at=done_wall,
                    monotonic=done_mono,
                    reason="qemu process started",
                )
                rec.lifecycle.transition(
                    SessionState.READY,
                    at=done_wall,
                    monotonic=done_mono,
                    reason="stream endpoint allocated",
                )
                rec.lifecycle.transition(
                    SessionState.ACTIVE,
                    at=done_wall,
                    monotonic=done_mono,
                    reason="promoted session active",
                )
                self._sessions[rec.session_id] = rec
                self._sessions_promoted_total += 1
                promoted.append(rec.session_id)
        return promoted

    def reap_expired(self) -> list[str]:
        with self._lock:
            reaped = self._reap_unlocked(self._clock())
        if reaped:
            self._promote_from_queue()
        return reaped

    def reconcile_orphans(self) -> list[str]:
        """Detect and clean orphan session directories/overlays/processes left after crash."""
        with self._lock:
            known = set(self._sessions.keys()) | set(self._reserved_ids)
        cleaned = reconcile_orphan_overlays(
            self.config.overlay_dir,
            known,
            dry_run=self.config.dry_run,
        )
        if cleaned:
            with self._lock:
                self._orphans_reconciled_total += len(cleaned)
        return cleaned

    def _check_admission_unlocked(
        self, client_ip: str, now_mono: float, *, allow_queue: bool = True
    ) -> bool:
        """Validate service availability, rate limit, and capacity.

        Returns True if an immediate VM slot is available, False if the request
        must enter the queue. Raises CapacityExceededError / RateLimitExceededError
        / ServiceDisabledError otherwise.
        """
        if self._shutting_down:
            raise CapacityExceededError("Orchestrator is shutting down")
        if self._disabled:
            raise ServiceDisabledError(
                "HorneroOS Playground is temporarily disabled by administrator"
            )

        ip_window = self._prune_ip_window(client_ip, now_mono)
        if ip_window is not None and len(ip_window) >= self.config.rate_limit_per_ip_per_hour:
            self._rate_limited_total += 1
            raise RateLimitExceededError(
                "Hourly session rate limit exceeded for this IP address"
            )

        if len(self._sessions) + self._reserved_slots < self.config.max_sessions:
            return True

        if not allow_queue or len(self._queue) >= self.config.max_queue_size:
            self._capacity_rejected_total += 1
            raise CapacityExceededError(
                "All HorneroOS Playground VM slots and queue are currently full; "
                "please retry shortly"
            )
        return False

    def create_session(
        self,
        *,
        client_ip: str,
        edition: str = "desktop",
        display_profile: str = "fhd",
        turnstile_token: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(edition, str) or edition not in ALLOWED_EDITIONS:
            raise ValidationError(
                f"Invalid edition {edition!r}; expected one of: {', '.join(ALLOWED_EDITIONS)}"
            )
        if not isinstance(display_profile, str) or display_profile not in PUBLIC_DISPLAY_PROFILES:
            raise ValidationError(
                f"Invalid display_profile {display_profile!r}; expected one of: "
                f"{', '.join(PUBLIC_DISPLAY_PROFILES)}"
            )
        if not client_ip or not isinstance(client_ip, str):
            raise ValidationError("Invalid client IP")
        if turnstile_token is not None and not isinstance(turnstile_token, str):
            raise InvalidRequestError("turnstile_token must be a string")
        cleaned_idem: str | None = None
        if idempotency_key is not None:
            if not isinstance(idempotency_key, str) or not IDEMPOTENCY_KEY_RE.fullmatch(
                idempotency_key.strip()
            ):
                raise InvalidRequestError("Invalid Idempotency-Key header")
            cleaned_idem = idempotency_key.strip()

        resolution = resolve_display_dimensions(display_profile)

        # Idempotency check under lock before external Turnstile call
        if cleaned_idem is not None:
            with self._lock:
                now_mono = self._clock()
                self._reap_unlocked(now_mono)
                existing = self._idempotency.get((client_ip, cleaned_idem))
                if existing is not None:
                    if (
                        existing.edition != edition
                        or existing.display_profile != display_profile
                    ):
                        raise ConflictError(
                            "Idempotency-Key already used with different session parameters"
                        )
                    rec = self._sessions.get(existing.session_id) or self._queued_by_id.get(
                        existing.session_id
                    )
                    if rec is not None:
                        pos = self._queue_position_unlocked(rec.session_id)
                        payload = rec.to_public_dict(now_monotonic=now_mono, queue_position=pos)
                        payload["token"] = existing.token
                        payload["ttl_seconds"] = self.config.session_ttl_seconds
                        payload["idle_timeout_seconds"] = self.config.idle_timeout_seconds
                        payload["idempotent_replay"] = True
                        return payload

        turnstile_secret = self._resolve_turnstile_secret()
        cleaned_turnstile: str | None = None
        if turnstile_secret is not None:
            if not turnstile_token or not turnstile_token.strip():
                raise TurnstileRequiredError("Missing Cloudflare Turnstile verification token")
            cleaned_turnstile = turnstile_token.strip()

        # Quick admission pre-check under lock before external Turnstile HTTP I/O.
        with self._lock:
            now_mono = self._clock()
            self._reap_unlocked(now_mono)
            self._check_admission_unlocked(client_ip, now_mono)

        # Perform Turnstile HTTP verification outside self._lock so other API callers do not block.
        if turnstile_secret is not None and cleaned_turnstile is not None:
            self._verify_turnstile_external(turnstile_secret, client_ip, cleaned_turnstile)

        # Atomically either reserve a VM slot OR enqueue the session.
        with self._lock:
            now_mono = self._clock()
            now_wall = self._wall_clock()
            self._reap_unlocked(now_mono)
            immediate = self._check_admission_unlocked(client_ip, now_mono)
            session_id = secrets.token_hex(12)
            bearer_token = secrets.token_urlsafe(32)
            tracker = LifecycleTracker(
                initial_state=SessionState.REQUESTED,
                at=now_wall,
                monotonic=now_mono,
                reason="session requested",
            )

            if not immediate:
                tracker.transition(
                    SessionState.QUEUED,
                    at=now_wall,
                    monotonic=now_mono,
                    reason="capacity full; queued",
                )
                expires_mono = now_mono + float(self.config.session_ttl_seconds)
                expires_wall = now_wall + float(self.config.session_ttl_seconds)
                rec = SessionRecord(
                    session_id=session_id,
                    edition=edition,
                    display_profile=display_profile,
                    display_resolution=resolution,
                    client_ip=client_ip,
                    token_hash=_hash_token(bearer_token),
                    created_monotonic=now_mono,
                    expires_monotonic=expires_mono,
                    last_heartbeat_monotonic=now_mono,
                    created_at=now_wall,
                    expires_at=expires_wall,
                    stream_url="",
                    backend=self.config.streaming_backend,
                    capabilities=self._capabilities_for_backend(),
                    lifecycle=tracker,
                    handle=None,
                )
                self._queue.append(rec)
                self._queued_by_id[session_id] = rec
                self._sessions_queued_total += 1
                self._record_ip_and_idempotency_unlocked(
                    client_ip=client_ip,
                    now_mono=now_mono,
                    cleaned_idem=cleaned_idem,
                    edition=edition,
                    display_profile=display_profile,
                    session_id=session_id,
                    bearer_token=bearer_token,
                )
                pos = len(self._queue)
                payload = rec.to_public_dict(now_monotonic=now_mono, queue_position=pos)
                payload["token"] = bearer_token
                payload["ttl_seconds"] = self.config.session_ttl_seconds
                payload["idle_timeout_seconds"] = self.config.idle_timeout_seconds
                return payload

            tracker.transition(
                SessionState.ALLOCATING,
                at=now_wall,
                monotonic=now_mono,
                reason="slot reserved",
            )
            self._reserved_slots += 1
            self._reserved_ids.add(session_id)

        try:
            handle = self.hypervisor.start_session(
                session_id,
                edition,
                self.config,
                display_resolution=resolution,
            )
        except Exception:
            with self._lock:
                self._reserved_slots -= 1
                self._reserved_ids.discard(session_id)
            raise

        with self._lock:
            self._reserved_slots -= 1
            self._reserved_ids.discard(session_id)
            if self._shutting_down or self._disabled:
                self.hypervisor.stop_session(handle)
                raise ServiceDisabledError(
                    "Orchestrator is disabled or shutting down"
                ) if self._disabled else CapacityExceededError("Orchestrator is shutting down")

            now_mono = self._clock()
            now_wall = self._wall_clock()
            tracker.transition(
                SessionState.BOOTING,
                at=now_wall,
                monotonic=now_mono,
                reason="qemu process started",
            )
            tracker.transition(
                SessionState.READY,
                at=now_wall,
                monotonic=now_mono,
                reason="stream endpoint allocated",
            )
            tracker.transition(
                SessionState.ACTIVE,
                at=now_wall,
                monotonic=now_mono,
                reason="session ready for visitor",
            )
            expires_mono = now_mono + float(self.config.session_ttl_seconds)
            expires_wall = now_wall + float(self.config.session_ttl_seconds)
            rec = SessionRecord(
                session_id=session_id,
                edition=edition,
                display_profile=display_profile,
                display_resolution=resolution,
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
                lifecycle=tracker,
                handle=handle,
            )
            self._sessions[session_id] = rec
            self._sessions_created_total += 1
            self._record_ip_and_idempotency_unlocked(
                client_ip=client_ip,
                now_mono=now_mono,
                cleaned_idem=cleaned_idem,
                edition=edition,
                display_profile=display_profile,
                session_id=session_id,
                bearer_token=bearer_token,
            )

            payload = rec.to_public_dict(now_monotonic=now_mono)
            payload["token"] = bearer_token
            payload["ttl_seconds"] = self.config.session_ttl_seconds
            payload["idle_timeout_seconds"] = self.config.idle_timeout_seconds
            return payload

    def _record_ip_and_idempotency_unlocked(
        self,
        *,
        client_ip: str,
        now_mono: float,
        cleaned_idem: str | None,
        edition: str,
        display_profile: str,
        session_id: str,
        bearer_token: str,
    ) -> None:
        ip_window = self._prune_ip_window(client_ip, now_mono)
        if ip_window is None:
            ip_window = deque()
            self._ip_requests[client_ip] = ip_window
        ip_window.append(now_mono)

        if cleaned_idem is not None:
            self._idempotency[(client_ip, cleaned_idem)] = _IdempotencyEntry(
                created_monotonic=now_mono,
                expires_monotonic=now_mono + float(self.config.idempotency_ttl_seconds),
                client_ip=client_ip,
                edition=edition,
                display_profile=display_profile,
                session_id=session_id,
                token=bearer_token,
            )

    def _authenticate_unlocked(self, session_id: str, bearer_token: str | None) -> SessionRecord:
        if not SESSION_ID_RE.fullmatch(session_id):
            raise ValidationError("Invalid session identifier format")
        self._reap_unlocked(self._clock())
        rec = self._sessions.get(session_id) or self._queued_by_id.get(session_id)
        if rec is None:
            raise SessionNotFoundError("Session not found or expired")
        if not bearer_token:
            raise UnauthorizedError("Missing bearer token")
        provided_hash = _hash_token(bearer_token)
        if not hmac.compare_digest(rec.token_hash, provided_hash):
            raise UnauthorizedError("Invalid session bearer token")
        return rec

    def get_session(self, session_id: str, bearer_token: str | None) -> dict[str, Any]:
        promoted_needed = False
        with self._lock:
            now_mono = self._clock()
            reaped = self._reap_unlocked(now_mono)
            if reaped:
                promoted_needed = True
        if promoted_needed:
            self._promote_from_queue()
        with self._lock:
            now_mono = self._clock()
            rec = self._authenticate_unlocked(session_id, bearer_token)
            pos = self._queue_position_unlocked(session_id)
            return rec.to_public_dict(now_monotonic=now_mono, queue_position=pos)

    def heartbeat(self, session_id: str, bearer_token: str | None) -> dict[str, Any]:
        with self._lock:
            now_mono = self._clock()
            now_wall = self._wall_clock()
            rec = self._authenticate_unlocked(session_id, bearer_token)
            rec.last_heartbeat_monotonic = now_mono
            if rec.lifecycle.state in {SessionState.READY, SessionState.IDLE}:
                rec.lifecycle.transition(
                    SessionState.ACTIVE,
                    at=now_wall,
                    monotonic=now_mono,
                    reason="visitor heartbeat",
                )
            pos = self._queue_position_unlocked(session_id)
            data = rec.to_public_dict(now_monotonic=now_mono, queue_position=pos)
            data["heartbeat_ack"] = True
            return data

    def reset_session(self, session_id: str, bearer_token: str | None) -> dict[str, Any]:
        """Reset an active/ready/idle session's ephemeral CoW overlay cleanly."""
        with self._lock:
            now_mono = self._clock()
            now_wall = self._wall_clock()
            rec = self._authenticate_unlocked(session_id, bearer_token)
            if rec.lifecycle.state == SessionState.QUEUED or rec.handle is None:
                raise ConflictError("Cannot reset a queued session before VM allocation")
            if rec.lifecycle.state not in {
                SessionState.ACTIVE,
                SessionState.READY,
                SessionState.IDLE,
            }:
                raise ConflictError(
                    f"Cannot reset session in state {rec.lifecycle.state.value!r}"
                )
            rec.lifecycle.transition(
                SessionState.RESETTING,
                at=now_wall,
                monotonic=now_mono,
                reason="visitor requested overlay reset",
            )
            old_handle = rec.handle

        try:
            new_handle = self.hypervisor.reset_session(old_handle, self.config)
        except Exception:
            with self._lock:
                fail_mono = self._clock()
                fail_wall = self._wall_clock()
                self._sessions.pop(session_id, None)
                rec.lifecycle.transition(
                    SessionState.FAILED,
                    at=fail_wall,
                    monotonic=fail_mono,
                    reason="overlay reset failed",
                )
            self._promote_from_queue()
            raise

        with self._lock:
            done_mono = self._clock()
            done_wall = self._wall_clock()
            rec.handle = new_handle
            rec.stream_url = self._stream_url(session_id, new_handle.stream_port)
            rec.last_heartbeat_monotonic = done_mono
            rec.lifecycle.transition(
                SessionState.READY,
                at=done_wall,
                monotonic=done_mono,
                reason="ephemeral overlay reset complete",
            )
            self._sessions_reset_total += 1
            data = rec.to_public_dict(now_monotonic=done_mono)
            data["reset"] = True
            return data

    def terminate_session(self, session_id: str, bearer_token: str | None) -> dict[str, Any]:
        with self._lock:
            rec = self._authenticate_unlocked(session_id, bearer_token)
            self._destroy_record_unlocked(rec, reason="visitor terminated session")
        self._promote_from_queue()
        return {"session_id": session_id, "terminated": True, "state": SessionState.DESTROYED.value}

    def _destroy_record_unlocked(self, rec: SessionRecord, *, reason: str) -> None:
        now_mono = self._clock()
        now_wall = self._wall_clock()
        if rec.session_id in self._queued_by_id:
            self._queued_by_id.pop(rec.session_id, None)
            if rec in self._queue:
                self._queue.remove(rec)
            if rec.lifecycle.state != SessionState.DESTROYED:
                rec.lifecycle.transition(
                    SessionState.TERMINATING,
                    at=now_wall,
                    monotonic=now_mono,
                    reason=reason,
                )
                rec.lifecycle.transition(
                    SessionState.DESTROYED,
                    at=now_wall,
                    monotonic=now_mono,
                    reason="queued session removed",
                )
            self._sessions_terminated_total += 1
            return

        self._sessions.pop(rec.session_id, None)
        if rec.lifecycle.state not in {SessionState.TERMINATING, SessionState.DESTROYED}:
            rec.lifecycle.transition(
                SessionState.TERMINATING,
                at=now_wall,
                monotonic=now_mono,
                reason=reason,
            )
        if rec.handle is not None:
            self.hypervisor.stop_session(rec.handle)
        if rec.lifecycle.state != SessionState.DESTROYED:
            rec.lifecycle.transition(
                SessionState.DESTROYED,
                at=now_wall,
                monotonic=now_mono,
                reason="overlay destroyed",
            )
        self._sessions_terminated_total += 1

    def set_kill_switch(self, *, disabled: bool) -> dict[str, Any]:
        """Emergency global kill-switch: disables new sessions and terminates active ones."""
        terminated_active: list[str] = []
        cancelled_queued: list[str] = []
        with self._lock:
            self._disabled = bool(disabled)
            if self._disabled:
                for rec in list(self._queue):
                    cancelled_queued.append(rec.session_id)
                    self._destroy_record_unlocked(rec, reason="admin kill-switch enabled")
                for rec in list(self._sessions.values()):
                    terminated_active.append(rec.session_id)
                    self._destroy_record_unlocked(rec, reason="admin kill-switch enabled")
        return {
            "disabled": self._disabled,
            "terminated_sessions": terminated_active,
            "cancelled_queued": cancelled_queued,
        }

    def admin_terminate_session(self, session_id: str) -> dict[str, Any]:
        """Administrative session termination bypassing visitor token check."""
        if not SESSION_ID_RE.fullmatch(session_id):
            raise ValidationError("Invalid session identifier format")
        with self._lock:
            rec = self._sessions.get(session_id) or self._queued_by_id.get(session_id)
            if rec is None:
                raise SessionNotFoundError("Session not found or expired")
            self._destroy_record_unlocked(rec, reason="admin terminated session")
        self._promote_from_queue()
        return {
            "session_id": session_id,
            "terminated": True,
            "admin": True,
            "state": SessionState.DESTROYED.value,
        }

    def public_status(self) -> dict[str, Any]:
        with self._lock:
            self._reap_unlocked(self._clock())
            return {
                "status": "disabled" if self._disabled else "ok",
                "disabled": self._disabled,
                "active_sessions": len(self._sessions),
                "max_sessions": self.config.max_sessions,
                "queued_sessions": len(self._queue),
                "max_queue_size": self.config.max_queue_size,
                "session_ttl_seconds": self.config.session_ttl_seconds,
                "idle_timeout_seconds": self.config.idle_timeout_seconds,
                "backend": self.config.streaming_backend,
                "display_profiles": list(PUBLIC_DISPLAY_PROFILES),
            }

    def shutdown_all(self) -> None:
        with self._lock:
            self._shutting_down = True
            for rec in list(self._queue):
                self._destroy_record_unlocked(rec, reason="orchestrator shutdown")
            for rec in list(self._sessions.values()):
                self._destroy_record_unlocked(rec, reason="orchestrator shutdown")

    def metrics_snapshot(self) -> dict[str, Any]:
        with self._lock:
            reaped = self._reap_unlocked(self._clock())
        if reaped:
            self._promote_from_queue()
        with self._lock:
            return {
                "active_sessions": len(self._sessions),
                "queued_sessions": len(self._queue),
                "max_sessions": self.config.max_sessions,
                "max_queue_size": self.config.max_queue_size,
                "disabled": int(self._disabled),
                "sessions_created_total": self._sessions_created_total,
                "sessions_queued_total": self._sessions_queued_total,
                "sessions_promoted_total": self._sessions_promoted_total,
                "sessions_reset_total": self._sessions_reset_total,
                "sessions_expired_total": self._sessions_expired_total,
                "sessions_idle_reaped_total": self._sessions_idle_reaped_total,
                "sessions_terminated_total": self._sessions_terminated_total,
                "orphans_reconciled_total": self._orphans_reconciled_total,
                "rate_limited_total": self._rate_limited_total,
                "capacity_rejected_total": self._capacity_rejected_total,
            }

    def prometheus_metrics(self) -> str:
        snap = self.metrics_snapshot()
        lines = [
            "# HELP hornero_playground_active_sessions Currently running ephemeral VMs.",
            "# TYPE hornero_playground_active_sessions gauge",
            f"hornero_playground_active_sessions {snap['active_sessions']}",
            "# HELP hornero_playground_queued_sessions Currently queued public requests.",
            "# TYPE hornero_playground_queued_sessions gauge",
            f"hornero_playground_queued_sessions {snap['queued_sessions']}",
            "# HELP hornero_playground_max_sessions Configured concurrency cap.",
            "# TYPE hornero_playground_max_sessions gauge",
            f"hornero_playground_max_sessions {snap['max_sessions']}",
            "# HELP hornero_playground_disabled Emergency kill-switch state (1=disabled).",
            "# TYPE hornero_playground_disabled gauge",
            f"hornero_playground_disabled {snap['disabled']}",
            "# HELP hornero_playground_sessions_created_total Total sessions created.",
            "# TYPE hornero_playground_sessions_created_total counter",
            f"hornero_playground_sessions_created_total {snap['sessions_created_total']}",
            "# HELP hornero_playground_sessions_queued_total Total sessions queued.",
            "# TYPE hornero_playground_sessions_queued_total counter",
            f"hornero_playground_sessions_queued_total {snap['sessions_queued_total']}",
            "# HELP hornero_playground_sessions_promoted_total Queued sessions promoted to VMs.",
            "# TYPE hornero_playground_sessions_promoted_total counter",
            f"hornero_playground_sessions_promoted_total {snap['sessions_promoted_total']}",
            "# HELP hornero_playground_sessions_reset_total Overlay resets executed.",
            "# TYPE hornero_playground_sessions_reset_total counter",
            f"hornero_playground_sessions_reset_total {snap['sessions_reset_total']}",
            "# HELP hornero_playground_sessions_expired_total Sessions reaped on TTL expiry.",
            "# TYPE hornero_playground_sessions_expired_total counter",
            f"hornero_playground_sessions_expired_total {snap['sessions_expired_total']}",
            "# HELP hornero_playground_sessions_idle_reaped_total Sessions reaped on idle timeout.",
            "# TYPE hornero_playground_sessions_idle_reaped_total counter",
            f"hornero_playground_sessions_idle_reaped_total {snap['sessions_idle_reaped_total']}",
            "# HELP hornero_playground_sessions_terminated_total Sessions explicitly terminated.",
            "# TYPE hornero_playground_sessions_terminated_total counter",
            f"hornero_playground_sessions_terminated_total {snap['sessions_terminated_total']}",
            "# HELP hornero_playground_orphans_reconciled_total Orphan directories cleaned.",
            "# TYPE hornero_playground_orphans_reconciled_total counter",
            f"hornero_playground_orphans_reconciled_total {snap['orphans_reconciled_total']}",
            "# HELP hornero_playground_rate_limited_total Requests rejected by per-IP rate limit.",
            "# TYPE hornero_playground_rate_limited_total counter",
            f"hornero_playground_rate_limited_total {snap['rate_limited_total']}",
            "# HELP hornero_playground_capacity_rejected_total Requests rejected by cap.",
            "# TYPE hornero_playground_capacity_rejected_total counter",
            f"hornero_playground_capacity_rejected_total {snap['capacity_rejected_total']}",
        ]
        return "\n".join(lines) + "\n"
