"""Recording profiles and real ffprobe media validation."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class MediaValidationError(ValueError):
    """Raised when a recorded video file fails resolution, FPS, or codec checks."""


@dataclass(frozen=True, slots=True)
class RecordingProfile:
    """Target capture specifications for Presenter Mode & Demo Studio."""

    name: str
    display_profile: str
    width: int
    height: int
    target_fps: int
    min_fps: float
    master_container: str
    preview_container: str
    video_codec: str
    audio_codec: str
    crf: int
    description: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "display_profile": self.display_profile,
            "width": self.width,
            "height": self.height,
            "target_fps": self.target_fps,
            "min_fps": self.min_fps,
            "master_container": self.master_container,
            "preview_container": self.preview_container,
            "video_codec": self.video_codec,
            "audio_codec": self.audio_codec,
            "crf": self.crf,
            "description": self.description,
        }


RECORDING_PROFILES: dict[str, RecordingProfile] = {
    "youtube-fhd": RecordingProfile(
        name="youtube-fhd",
        display_profile="fhd",
        width=1920,
        height=1080,
        target_fps=60,
        min_fps=58.0,
        master_container="mkv",
        preview_container="mp4",
        video_codec="h264",
        audio_codec="flac",
        crf=14,
        description="Official HorneroOS YouTube 1080p60 mastering profile",
    ),
    "youtube-qhd": RecordingProfile(
        name="youtube-qhd",
        display_profile="qhd",
        width=2560,
        height=1440,
        target_fps=60,
        min_fps=58.0,
        master_container="mkv",
        preview_container="mp4",
        video_codec="h264",
        audio_codec="flac",
        crf=14,
        description="YouTube 1440p60 high-DPI desktop walkthrough profile",
    ),
    "youtube-4k": RecordingProfile(
        name="youtube-4k",
        display_profile="uhd4k",
        width=3840,
        height=2160,
        target_fps=60,
        min_fps=58.0,
        master_container="mkv",
        preview_container="mp4",
        video_codec="h264",
        audio_codec="flac",
        crf=15,
        description="YouTube 2160p60 4K release highlight mastering profile",
    ),
    "website-preview": RecordingProfile(
        name="website-preview",
        display_profile="fhd",
        width=1920,
        height=1080,
        target_fps=30,
        min_fps=28.0,
        master_container="mkv",
        preview_container="mp4",
        video_codec="h264",
        audio_codec="aac",
        crf=20,
        description="Website hero / feature loop preview (1080p30)",
    ),
    "social-vertical": RecordingProfile(
        name="social-vertical",
        display_profile="vertical",
        width=1080,
        height=1920,
        target_fps=60,
        min_fps=58.0,
        master_container="mkv",
        preview_container="mp4",
        video_codec="h264",
        audio_codec="flac",
        crf=16,
        description="9:16 vertical Shorts/Reels 1080x1920@60fps capture profile",
    ),
    "lightweight": RecordingProfile(
        name="lightweight",
        display_profile="hd",
        width=1280,
        height=720,
        target_fps=30,
        min_fps=28.0,
        master_container="mkv",
        preview_container="mp4",
        video_codec="h264",
        audio_codec="aac",
        crf=23,
        description="Lightweight 720p30 capture for low-overhead issue repros",
    ),
}

ALLOWED_RECORDING_PROFILES: tuple[str, ...] = tuple(RECORDING_PROFILES.keys())


@dataclass(frozen=True, slots=True)
class MediaProbeResult:
    """Structured metadata extracted by ffprobe."""

    path: Path
    width: int
    height: int
    avg_fps: float
    codec: str
    duration_seconds: float
    has_audio: bool
    pix_fmt: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "width": self.width,
            "height": self.height,
            "avg_fps": round(self.avg_fps, 3),
            "codec": self.codec,
            "duration_seconds": round(self.duration_seconds, 3),
            "has_audio": self.has_audio,
            "pix_fmt": self.pix_fmt,
        }


def _parse_rate(rate_str: str | None) -> float:
    if not rate_str or rate_str in {"0/0", "N/A"}:
        return 0.0
    if "/" in rate_str:
        num_s, den_s = rate_str.split("/", 1)
        num = float(num_s)
        den = float(den_s)
        return num / den if den > 0 else 0.0
    return float(rate_str)


def probe_media_file(path: Path) -> MediaProbeResult:
    """Inspect a real video file using ffprobe."""
    if not path.is_file():
        raise MediaValidationError(f"Media file does not exist: {path}")
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise MediaValidationError("ffprobe binary is required to validate media files")

    res = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        raise MediaValidationError(f"ffprobe failed on {path}: {res.stderr.strip()}")

    try:
        data = json.loads(res.stdout)
    except json.JSONDecodeError as exc:
        raise MediaValidationError(f"Invalid ffprobe JSON output for {path}") from exc

    streams = data.get("streams") or []
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video_stream is None:
        raise MediaValidationError(f"No video stream found in {path}")
    has_audio = any(s.get("codec_type") == "audio" for s in streams)

    width = int(video_stream.get("width") or 0)
    height = int(video_stream.get("height") or 0)
    avg_fps = _parse_rate(video_stream.get("avg_frame_rate"))
    if avg_fps <= 0:
        avg_fps = _parse_rate(video_stream.get("r_frame_rate"))
    codec = str(video_stream.get("codec_name") or "")
    pix_fmt = str(video_stream.get("pix_fmt") or "")

    duration = 0.0
    raw_duration = video_stream.get("duration") or (data.get("format") or {}).get("duration")
    if raw_duration not in (None, "N/A"):
        duration = float(raw_duration)

    return MediaProbeResult(
        path=path,
        width=width,
        height=height,
        avg_fps=avg_fps,
        codec=codec,
        duration_seconds=duration,
        has_audio=has_audio,
        pix_fmt=pix_fmt,
    )


def validate_media_file(
    path: Path,
    profile_name: str,
    *,
    expected_fps: int | None = None,
    expected_width: int | None = None,
    expected_height: int | None = None,
) -> MediaProbeResult:
    """Validate width, height, actual average FPS, codec, and duration against a profile."""
    if profile_name not in RECORDING_PROFILES:
        raise MediaValidationError(f"Unknown recording profile: {profile_name!r}")
    profile = RECORDING_PROFILES[profile_name]
    probe = probe_media_file(path)

    exp_w = expected_width if expected_width is not None else profile.width
    exp_h = expected_height if expected_height is not None else profile.height
    if probe.width != exp_w or probe.height != exp_h:
        raise MediaValidationError(
            f"Resolution mismatch for {path.name}: got {probe.width}x{probe.height}, "
            f"expected {exp_w}x{exp_h} ({profile_name})"
        )

    if not probe.codec:
        raise MediaValidationError(f"Missing video codec in {path.name}")

    if probe.duration_seconds <= 0:
        raise MediaValidationError(f"Invalid non-positive duration in {path.name}")

    min_fps = (
        max(1.0, float(expected_fps) - 2.0)
        if expected_fps is not None
        else profile.min_fps
    )
    if probe.avg_fps < min_fps:
        raise MediaValidationError(
            f"FPS below threshold for {path.name} ({profile_name}): "
            f"actual {probe.avg_fps:.2f} fps < minimum {min_fps:.2f} fps"
        )

    return probe
