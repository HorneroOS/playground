"""Strictly isolated Private Presenter Mode session, checkpoint, and recording manager."""

from __future__ import annotations

import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hornero_playground.config import (
    ALLOWED_DISPLAY_PROFILES,
    ALLOWED_EDITIONS,
    OrchestratorConfig,
    resolve_display_dimensions,
)
from hornero_playground.hypervisor import (
    SESSION_ID_RE,
    DryRunHypervisorAdapter,
    HypervisorAdapter,
    QemuKvmAdapter,
    VmHandle,
)
from hornero_playground.lifecycle import LifecycleTracker, SessionState
from hornero_playground.manager import (
    ConflictError,
    SessionNotFoundError,
    ValidationError,
)
from hornero_playground.recording import (
    RECORDING_PROFILES,
    validate_media_file,
)

CHECKPOINT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
SCENARIO_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


@dataclass(slots=True)
class CheckpointRecord:
    """Named private checkpoint inside a Presenter Mode session."""

    name: str
    created_at: float
    overlay_snapshot_ref: str
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "created_at": int(self.created_at),
            "overlay_snapshot_ref": self.overlay_snapshot_ref,
            "notes": self.notes,
        }


@dataclass(slots=True)
class RecordingArtifact:
    """Private recording entry managed by Presenter Mode."""

    recording_id: str
    profile: str
    width: int
    height: int
    fps: int
    started_at: float
    stopped_at: float | None = None
    status: str = "recording"
    master_path: str = ""
    preview_path: str = ""
    validated: bool = False
    probe: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "recording_id": self.recording_id,
            "profile": self.profile,
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "started_at": int(self.started_at),
            "stopped_at": int(self.stopped_at) if self.stopped_at is not None else None,
            "status": self.status,
            "master_path": self.master_path,
            "preview_path": self.preview_path,
            "validated": self.validated,
            "probe": self.probe,
        }


@dataclass(slots=True)
class PresenterSessionRecord:
    """Private Presenter Mode session record (strictly isolated from public pool)."""

    session_id: str
    edition: str
    scenario: str | None
    display_profile: str
    display_resolution: tuple[int, int]
    fps: int
    ttl_seconds: int
    persistent_overlay: bool
    created_monotonic: float
    expires_monotonic: float
    created_at: float
    expires_at: float
    stream_url: str
    backend: str
    lifecycle: LifecycleTracker
    handle: VmHandle
    session_dir: Path
    checkpoints: dict[str, CheckpointRecord] = field(default_factory=dict)
    active_checkpoint: str | None = None
    recordings: list[RecordingArtifact] = field(default_factory=list)
    active_recording_id: str | None = None

    def to_dict(self, *, now_monotonic: float) -> dict[str, Any]:
        width, height = self.display_resolution
        return {
            "session_id": self.session_id,
            "mode": "presenter",
            "edition": self.edition,
            "scenario": self.scenario,
            "display_profile": self.display_profile,
            "resolution": {"width": width, "height": height},
            "fps": self.fps,
            "ttl_seconds": self.ttl_seconds,
            "remaining_seconds": max(0, int(self.expires_monotonic - now_monotonic)),
            "persistent_overlay": self.persistent_overlay,
            "state": self.lifecycle.state.value,
            "stream_url": self.stream_url,
            "backend": self.backend,
            "active_checkpoint": self.active_checkpoint,
            "checkpoints": [cp.to_dict() for cp in self.checkpoints.values()],
            "active_recording_id": self.active_recording_id,
            "recordings": [rec.to_dict() for rec in self.recordings],
            "state_history": self.lifecycle.history_dicts(),
        }


def _default_recording_profile_for_display(display_profile: str) -> str:
    return {
        "hd": "lightweight",
        "fhd": "youtube-fhd",
        "qhd": "youtube-qhd",
        "uhd4k": "youtube-4k",
        "vertical": "social-vertical",
    }.get(display_profile, "youtube-fhd")


class PresenterManager:
    """Manages private Presenter Mode sessions, checkpoints, and recording manifests."""

    def __init__(
        self,
        config: OrchestratorConfig,
        *,
        hypervisor: HypervisorAdapter | None = None,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self.config = config
        if hypervisor is not None:
            self.hypervisor = hypervisor
        elif config.dry_run:
            self.hypervisor = DryRunHypervisorAdapter(base_port=27000)
        else:
            self.hypervisor = QemuKvmAdapter()
        self._clock = clock
        self._wall_clock = wall_clock
        self._lock = threading.RLock()
        self._sessions: dict[str, PresenterSessionRecord] = {}
        self._presenter_dir = config.resolved_presenter_dir()

    def _presenter_config(self) -> OrchestratorConfig:
        """Return an isolated config whose overlay_dir points inside presenter_data_dir."""
        sessions_root = self._presenter_dir / "overlays"
        return OrchestratorConfig(
            max_sessions=self.config.max_sessions,
            session_ttl_seconds=self.config.session_ttl_seconds,
            idle_timeout_seconds=self.config.idle_timeout_seconds,
            max_queue_size=0,
            rate_limit_per_ip_per_hour=self.config.rate_limit_per_ip_per_hour,
            ram_mb=self.config.ram_mb,
            vcpus=self.config.vcpus,
            egress_mode=self.config.egress_mode,
            streaming_backend=self.config.streaming_backend,
            base_image_path=self.config.base_image_path,
            overlay_dir=sessions_root,
            presenter_data_dir=self._presenter_dir,
            ovmf_code_path=self.config.ovmf_code_path,
            ovmf_vars_template=self.config.ovmf_vars_template,
            stream_public_base_url=self.config.stream_public_base_url,
            dry_run=self.config.dry_run,
        )

    def _stream_url(self, session_id: str, port: int) -> str:
        base = self.config.stream_public_base_url.rstrip("/")
        if base:
            return f"{base}/presenter/{self.config.streaming_backend}/{session_id}"
        return f"/stream/presenter/{self.config.streaming_backend}/{session_id}?port={port}"

    def _reap_unlocked(self, now_mono: float) -> None:
        now_wall = self._wall_clock()
        for sid, rec in list(self._sessions.items()):
            if now_mono >= rec.expires_monotonic:
                self._sessions.pop(sid, None)
                rec.lifecycle.transition(
                    SessionState.EXPIRED,
                    at=now_wall,
                    monotonic=now_mono,
                    reason="presenter ttl expired",
                )
                rec.lifecycle.transition(
                    SessionState.TERMINATING,
                    at=now_wall,
                    monotonic=now_mono,
                    reason="stopping presenter vm",
                )
                self.hypervisor.stop_session(rec.handle)
                rec.lifecycle.transition(
                    SessionState.DESTROYED,
                    at=now_wall,
                    monotonic=now_mono,
                    reason="presenter session cleaned",
                )

    def create_session(
        self,
        *,
        edition: str = "desktop",
        scenario: str | None = None,
        display_profile: str = "fhd",
        width: int | None = None,
        height: int | None = None,
        ttl_seconds: int = 3600,
        persistent_overlay: bool = False,
        fps: int | None = None,
    ) -> dict[str, Any]:
        if not isinstance(edition, str) or edition not in ALLOWED_EDITIONS:
            raise ValidationError(f"Invalid edition: {edition!r}")
        if scenario is not None and (
            not isinstance(scenario, str) or not SCENARIO_NAME_RE.fullmatch(scenario)
        ):
            raise ValidationError(f"Invalid scenario slug: {scenario!r}")
        if not isinstance(display_profile, str) or display_profile not in ALLOWED_DISPLAY_PROFILES:
            raise ValidationError(f"Invalid display_profile: {display_profile!r}")
        if (
            not isinstance(ttl_seconds, int)
            or isinstance(ttl_seconds, bool)
            or not (60 <= ttl_seconds <= self.config.presenter_max_ttl_seconds)
        ):
            raise ValidationError(
                "Presenter ttl_seconds must be an integer in "
                f"60..{self.config.presenter_max_ttl_seconds}"
            )
        if not isinstance(persistent_overlay, bool):
            raise ValidationError("persistent_overlay must be a boolean")

        resolved_fps = 60 if fps is None else fps
        if (
            not isinstance(resolved_fps, int)
            or isinstance(resolved_fps, bool)
            or not (1 <= resolved_fps <= 120)
        ):
            raise ValidationError("fps must be an integer in 1..120")

        try:
            resolution = resolve_display_dimensions(display_profile, width=width, height=height)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc

        session_id = secrets.token_hex(12)
        p_cfg = self._presenter_config()
        handle = self.hypervisor.start_session(
            session_id, edition, p_cfg, display_resolution=resolution
        )
        session_dir = (self._presenter_dir / "sessions" / session_id).resolve()
        session_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(session_dir, 0o700)

        with self._lock:
            now_mono = self._clock()
            now_wall = self._wall_clock()
            self._reap_unlocked(now_mono)
            tracker = LifecycleTracker(
                initial_state=SessionState.REQUESTED,
                at=now_wall,
                monotonic=now_mono,
                reason="presenter session requested",
            )
            for nxt, rsn in (
                (SessionState.ALLOCATING, "presenter slot allocated"),
                (SessionState.BOOTING, "presenter vm started"),
                (SessionState.READY, "presenter display ready"),
                (SessionState.ACTIVE, "presenter session active"),
            ):
                tracker.transition(nxt, at=now_wall, monotonic=now_mono, reason=rsn)

            rec = PresenterSessionRecord(
                session_id=session_id,
                edition=edition,
                scenario=scenario,
                display_profile=display_profile,
                display_resolution=resolution,
                fps=resolved_fps,
                ttl_seconds=ttl_seconds,
                persistent_overlay=persistent_overlay,
                created_monotonic=now_mono,
                expires_monotonic=now_mono + float(ttl_seconds),
                created_at=now_wall,
                expires_at=now_wall + float(ttl_seconds),
                stream_url=self._stream_url(session_id, handle.stream_port),
                backend=self.config.streaming_backend,
                lifecycle=tracker,
                handle=handle,
                session_dir=session_dir,
            )
            self._sessions[session_id] = rec
            return rec.to_dict(now_monotonic=now_mono)

    def _get_unlocked(self, session_id: str) -> PresenterSessionRecord:
        if not SESSION_ID_RE.fullmatch(session_id):
            raise ValidationError("Invalid presenter session identifier")
        self._reap_unlocked(self._clock())
        rec = self._sessions.get(session_id)
        if rec is None:
            raise SessionNotFoundError("Presenter session not found or expired")
        return rec

    def get_session(self, session_id: str) -> dict[str, Any]:
        with self._lock:
            now_mono = self._clock()
            rec = self._get_unlocked(session_id)
            return rec.to_dict(now_monotonic=now_mono)

    def delete_session(self, session_id: str) -> dict[str, Any]:
        with self._lock:
            now_mono = self._clock()
            now_wall = self._wall_clock()
            rec = self._get_unlocked(session_id)
            self._sessions.pop(session_id, None)
            rec.lifecycle.transition(
                SessionState.TERMINATING,
                at=now_wall,
                monotonic=now_mono,
                reason="presenter terminated session",
            )
            self.hypervisor.stop_session(rec.handle)
            if not rec.persistent_overlay:
                shutil.rmtree(rec.session_dir, ignore_errors=True)
            rec.lifecycle.transition(
                SessionState.DESTROYED,
                at=now_wall,
                monotonic=now_mono,
                reason="presenter session destroyed",
            )
            return {
                "session_id": session_id,
                "terminated": True,
                "persistent_overlay_preserved": rec.persistent_overlay,
            }

    def create_checkpoint(
        self, session_id: str, *, name: str, notes: str = ""
    ) -> dict[str, Any]:
        if not isinstance(name, str) or not CHECKPOINT_NAME_RE.fullmatch(name):
            raise ValidationError("Invalid checkpoint name")
        if not isinstance(notes, str):
            raise ValidationError("Checkpoint notes must be a string")

        with self._lock:
            now_wall = self._wall_clock()
            rec = self._get_unlocked(session_id)
            cp_dir = rec.session_dir / "checkpoints"
            cp_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            snapshot_ref = f"cp-{name}"
            if (
                not self.config.dry_run
                and rec.handle.overlay_path.is_file()
                and shutil.which("qemu-img") is not None
            ):
                subprocess.run(
                    ["qemu-img", "snapshot", "-c", snapshot_ref, str(rec.handle.overlay_path)],
                    check=True,
                    shell=False,
                )
            cp = CheckpointRecord(
                name=name,
                created_at=now_wall,
                overlay_snapshot_ref=snapshot_ref,
                notes=notes,
            )
            rec.checkpoints[name] = cp
            rec.active_checkpoint = name
            return {"session_id": session_id, "checkpoint": cp.to_dict()}

    def restore_checkpoint(self, session_id: str, *, name: str) -> dict[str, Any]:
        if not isinstance(name, str) or not CHECKPOINT_NAME_RE.fullmatch(name):
            raise ValidationError("Invalid checkpoint name")

        with self._lock:
            now_mono = self._clock()
            now_wall = self._wall_clock()
            rec = self._get_unlocked(session_id)
            cp = rec.checkpoints.get(name)
            if cp is None:
                raise SessionNotFoundError(f"Checkpoint not found: {name}")
            rec.lifecycle.transition(
                SessionState.RESETTING,
                at=now_wall,
                monotonic=now_mono,
                reason=f"restoring checkpoint {name}",
            )
            if (
                not self.config.dry_run
                and rec.handle.overlay_path.is_file()
                and shutil.which("qemu-img") is not None
            ):
                subprocess.run(
                    [
                        "qemu-img",
                        "snapshot",
                        "-a",
                        cp.overlay_snapshot_ref,
                        str(rec.handle.overlay_path),
                    ],
                    check=True,
                    shell=False,
                )
            rec.active_checkpoint = name
            rec.lifecycle.transition(
                SessionState.ACTIVE,
                at=now_wall,
                monotonic=now_mono,
                reason=f"checkpoint {name} restored",
            )
            return {
                "session_id": session_id,
                "restored": True,
                "checkpoint": cp.to_dict(),
                "state": rec.lifecycle.state.value,
            }

    def start_recording(
        self,
        session_id: str,
        *,
        profile: str | None = None,
        fps: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            now_wall = self._wall_clock()
            rec = self._get_unlocked(session_id)
            if rec.active_recording_id is not None:
                raise ConflictError("A recording is already active for this presenter session")

            profile_name = profile or _default_recording_profile_for_display(rec.display_profile)
            if profile_name not in RECORDING_PROFILES:
                raise ValidationError(f"Unsupported recording profile: {profile_name!r}")
            rprof = RECORDING_PROFILES[profile_name]
            target_fps = fps if fps is not None else rprof.target_fps
            if (
                not isinstance(target_fps, int)
                or isinstance(target_fps, bool)
                or not (1 <= target_fps <= 120)
            ):
                raise ValidationError("Recording fps must be an integer in 1..120")

            rec_id = f"rec-{secrets.token_hex(6)}"
            rec_dir = rec.session_dir / "recordings" / rec_id
            rec_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            master_path = rec_dir / f"desktop-master.{rprof.master_container}"
            preview_path = rec_dir / f"desktop-preview.{rprof.preview_container}"

            artifact = RecordingArtifact(
                recording_id=rec_id,
                profile=profile_name,
                width=rprof.width,
                height=rprof.height,
                fps=target_fps,
                started_at=now_wall,
                status="recording",
                master_path=str(master_path),
                preview_path=str(preview_path),
            )
            rec.recordings.append(artifact)
            rec.active_recording_id = rec_id
            return {
                "session_id": session_id,
                "recording": artifact.to_dict(),
                "profile_spec": rprof.to_dict(),
            }

    def stop_recording(
        self,
        session_id: str,
        *,
        validate_path: Path | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            now_wall = self._wall_clock()
            rec = self._get_unlocked(session_id)
            if rec.active_recording_id is None:
                raise ConflictError("No active recording in this presenter session")
            target = next(
                (r for r in rec.recordings if r.recording_id == rec.active_recording_id),
                None,
            )
            rec.active_recording_id = None
            if target is None:
                raise SessionNotFoundError("Active recording record missing")

            target.stopped_at = now_wall
            target.status = "completed"
            check_file = validate_path or Path(target.master_path)
            if check_file.is_file() and check_file.stat().st_size > 0:
                probe = validate_media_file(
                    check_file,
                    target.profile,
                    expected_fps=target.fps,
                    expected_width=target.width,
                    expected_height=target.height,
                )
                target.validated = True
                target.probe = probe.to_dict()

            return {"session_id": session_id, "recording": target.to_dict()}

    def list_recordings(self, session_id: str) -> dict[str, Any]:
        with self._lock:
            rec = self._get_unlocked(session_id)
            return {
                "session_id": session_id,
                "recordings": [item.to_dict() for item in rec.recordings],
            }

    def shutdown_all(self) -> None:
        with self._lock:
            for sid in list(self._sessions.keys()):
                self.delete_session(sid)
