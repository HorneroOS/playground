"""Editable Kdenlive (MLT XML) project & canonical scenario bundle exporter."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCENARIO_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


@dataclass(frozen=True, slots=True)
class ChapterMarker:
    """Timeline chapter marker for Kdenlive guides and YouTube timestamps."""

    start_seconds: float
    title: str
    notes: str = ""

    def format_youtube_ts(self) -> str:
        total = max(0, int(self.start_seconds))
        hours = total // 3600
        mins = (total % 3600) // 60
        secs = total % 60
        if hours > 0:
            return f"{hours:02d}:{mins:02d}:{secs:02d}"
        return f"{mins:02d}:{secs:02d}"

    def format_srt_ts(self, seconds: float) -> str:
        ms_total = max(0, int(round(seconds * 1000)))
        hours = ms_total // 3_600_000
        mins = (ms_total % 3_600_000) // 60_000
        secs = (ms_total % 60_000) // 1000
        ms = ms_total % 1000
        return f"{hours:02d}:{mins:02d}:{secs:02d},{ms:03d}"

    def format_vtt_ts(self, seconds: float) -> str:
        return self.format_srt_ts(seconds).replace(",", ".")


def format_chapters_txt(chapters: list[ChapterMarker]) -> str:
    """Format YouTube chapter timestamps (`00:00 Title`)."""
    lines = [f"{ch.format_youtube_ts()} {ch.title}" for ch in chapters]
    return "\n".join(lines) + ("\n" if lines else "")


def format_chapters_json(chapters: list[ChapterMarker]) -> str:
    payload = [
        {
            "start_seconds": ch.start_seconds,
            "timestamp": ch.format_youtube_ts(),
            "title": ch.title,
            "notes": ch.notes,
        }
        for ch in chapters
    ]
    return json.dumps({"chapters": payload}, indent=2) + "\n"


def format_subtitles_srt(
    chapters: list[ChapterMarker], *, total_duration_seconds: float
) -> str:
    """Generate a valid SRT subtitle skeleton aligned with scenario chapters."""
    lines: list[str] = []
    for idx, ch in enumerate(chapters, start=1):
        end_s = (
            chapters[idx].start_seconds
            if idx < len(chapters)
            else max(ch.start_seconds + 5.0, total_duration_seconds)
        )
        text = ch.notes.strip() or ch.title
        lines.append(
            f"{idx}\n"
            f"{ch.format_srt_ts(ch.start_seconds)} --> {ch.format_srt_ts(end_s)}\n"
            f"{text}\n"
        )
    return "\n".join(lines)


def format_subtitles_vtt(
    chapters: list[ChapterMarker], *, total_duration_seconds: float
) -> str:
    """Generate a valid WebVTT subtitle skeleton aligned with scenario chapters."""
    lines = ["WEBVTT", ""]
    for idx, ch in enumerate(chapters, start=1):
        end_s = (
            chapters[idx].start_seconds
            if idx < len(chapters)
            else max(ch.start_seconds + 5.0, total_duration_seconds)
        )
        text = ch.notes.strip() or ch.title
        lines.append(
            f"{idx}\n"
            f"{ch.format_vtt_ts(ch.start_seconds)} --> {ch.format_vtt_ts(end_s)}\n"
            f"{text}\n"
        )
    return "\n".join(lines)


def _frames_for_seconds(seconds: float, fps: int) -> int:
    return max(0, int(round(seconds * fps)))


def _frames_to_mlt_clock(frames: int, fps: int) -> str:
    total_ms = int(round((frames / max(1, fps)) * 1000))
    hours = total_ms // 3_600_000
    mins = (total_ms % 3_600_000) // 60_000
    secs = (total_ms % 60_000) // 1000
    ms = total_ms % 1000
    return f"{hours:02d}:{mins:02d}:{secs:02d}.{ms:03d}"


def build_kdenlive_xml(
    *,
    scenario: str,
    width: int = 1920,
    height: int = 1080,
    fps: int = 60,
    duration_seconds: float = 60.0,
    chapters: list[ChapterMarker] | None = None,
    master_video_rel: str = "recordings/desktop-master.mkv",
    system_audio_rel: str = "audio/system.flac",
    narration_audio_rel: str = "audio/narration.flac",
) -> str:
    """Build a valid, editable MLT XML `.kdenlive` project referencing relative assets."""
    chapter_list = chapters or [ChapterMarker(0.0, "Intro", f"HorneroOS {scenario}")]
    total_frames = max(1, _frames_for_seconds(duration_seconds, fps))
    intro_frames = min(total_frames, _frames_for_seconds(3.0, fps))
    outro_frames = min(total_frames, _frames_for_seconds(3.0, fps))

    mlt = ET.Element(
        "mlt",
        {
            "LC_NUMERIC": "C",
            "version": "7.24.0",
            "title": f"HorneroOS Studio - {scenario}",
            "producer": "main_bin",
        },
    )

    ET.SubElement(
        mlt,
        "profile",
        {
            "description": f"HorneroOS {width}x{height} {fps}fps",
            "width": str(width),
            "height": str(height),
            "progressive": "1",
            "sample_aspect_num": "1",
            "sample_aspect_den": "1",
            "display_aspect_num": str(width),
            "display_aspect_den": str(height),
            "frame_rate_num": str(fps),
            "frame_rate_den": "1",
            "colorspace": "709",
        },
    )

    def _add_producer(
        pid: str, resource: str, *, out_frame: int, title_text: str | None = None
    ) -> None:
        prod = ET.SubElement(
            mlt,
            "producer",
            {
                "id": pid,
                "in": "00:00:00.000",
                "out": _frames_to_mlt_clock(out_frame, fps),
            },
        )
        prop_res = ET.SubElement(prod, "property", {"name": "resource"})
        prop_res.text = resource
        prop_id = ET.SubElement(prod, "property", {"name": "kdenlive:id"})
        prop_id.text = pid
        if title_text is not None:
            prop_svc = ET.SubElement(prod, "property", {"name": "mlt_service"})
            prop_svc.text = "color"
            prop_name = ET.SubElement(prod, "property", {"name": "kdenlive:clipname"})
            prop_name.text = title_text

    # Producers: Intro title card, master recording, outro card, desktop audio, narration audio
    _add_producer(
        "producer_intro_title",
        "#0f1216",
        out_frame=intro_frames,
        title_text=f"HorneroOS Intro - {scenario}",
    )
    _add_producer("producer_master_video", master_video_rel, out_frame=total_frames)
    _add_producer(
        "producer_outro_card",
        "#0f1216",
        out_frame=outro_frames,
        title_text="HorneroOS Outro",
    )
    _add_producer("producer_system_audio", system_audio_rel, out_frame=total_frames)
    _add_producer("producer_narration_audio", narration_audio_rel, out_frame=total_frames)

    # Main bin + guide markers
    main_bin = ET.SubElement(mlt, "playlist", {"id": "main_bin"})
    guides_prop = ET.SubElement(main_bin, "property", {"name": "kdenlive:docproperties.guides"})
    guides_prop.text = json.dumps(
        [
            {
                "pos": _frames_for_seconds(ch.start_seconds, fps),
                "comment": ch.title,
                "type": 0,
            }
            for ch in chapter_list
        ]
    )
    for pid in (
        "producer_intro_title",
        "producer_master_video",
        "producer_outro_card",
        "producer_system_audio",
        "producer_narration_audio",
    ):
        ET.SubElement(main_bin, "entry", {"producer": pid})

    # Video track V1 (Intro + Master Recording + Outro)
    v1 = ET.SubElement(mlt, "playlist", {"id": "playlist_v1_video"})
    ET.SubElement(
        v1,
        "entry",
        {
            "producer": "producer_intro_title",
            "in": "00:00:00.000",
            "out": _frames_to_mlt_clock(intro_frames, fps),
        },
    )
    ET.SubElement(
        v1,
        "entry",
        {
            "producer": "producer_master_video",
            "in": "00:00:00.000",
            "out": _frames_to_mlt_clock(total_frames, fps),
        },
    )
    ET.SubElement(
        v1,
        "entry",
        {
            "producer": "producer_outro_card",
            "in": "00:00:00.000",
            "out": _frames_to_mlt_clock(outro_frames, fps),
        },
    )

    # Audio track A1 (Desktop PipeWire audio)
    a1 = ET.SubElement(mlt, "playlist", {"id": "playlist_a1_system_audio"})
    ET.SubElement(
        a1,
        "entry",
        {
            "producer": "producer_system_audio",
            "in": "00:00:00.000",
            "out": _frames_to_mlt_clock(total_frames, fps),
        },
    )

    # Audio track A2 (Optional presenter narration audio)
    a2 = ET.SubElement(mlt, "playlist", {"id": "playlist_a2_narration_audio"})
    ET.SubElement(
        a2,
        "entry",
        {
            "producer": "producer_narration_audio",
            "in": "00:00:00.000",
            "out": _frames_to_mlt_clock(total_frames, fps),
        },
    )

    tractor = ET.SubElement(
        mlt,
        "tractor",
        {
            "id": "tractor_timeline",
            "in": "00:00:00.000",
            "out": _frames_to_mlt_clock(total_frames + intro_frames + outro_frames, fps),
        },
    )
    ET.SubElement(tractor, "track", {"producer": "playlist_v1_video"})
    ET.SubElement(tractor, "track", {"producer": "playlist_a1_system_audio", "hide": "video"})
    ET.SubElement(tractor, "track", {"producer": "playlist_a2_narration_audio", "hide": "video"})

    ET.indent(mlt, space="  ")
    return '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(
        mlt, encoding="unicode"
    ) + "\n"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def export_scenario_bundle(
    *,
    output_parent_dir: Path,
    scenario: str,
    edition: str = "desktop",
    image_profile: str = "presenter",
    width: int = 1920,
    height: int = 1080,
    fps: int = 60,
    duration_seconds: float = 60.0,
    chapters: list[ChapterMarker] | None = None,
    master_video_src: Path | None = None,
    preview_video_src: Path | None = None,
    system_audio_src: Path | None = None,
    narration_audio_src: Path | None = None,
    screenshots: list[Path] | None = None,
    thumbnails: list[Path] | None = None,
    hornero_version: str = "2026.10",
    commit_sha: str = "unknown",
) -> Path:
    """Export the canonical `hornero-<scenario>/` editable production bundle."""
    if not SCENARIO_SLUG_RE.fullmatch(scenario):
        raise ValueError(f"Invalid scenario name: {scenario!r}")

    bundle_dir = output_parent_dir / f"hornero-{scenario}"
    recordings_dir = bundle_dir / "recordings"
    audio_dir = bundle_dir / "audio"
    screenshots_dir = bundle_dir / "screenshots"
    thumbnails_dir = bundle_dir / "thumbnails"

    for d in (recordings_dir, audio_dir, screenshots_dir, thumbnails_dir):
        d.mkdir(parents=True, exist_ok=True)

    master_dest = recordings_dir / "desktop-master.mkv"
    preview_dest = recordings_dir / "desktop-preview.mp4"
    sys_audio_dest = audio_dir / "system.flac"
    nar_audio_dest = audio_dir / "narration.flac"

    if master_video_src is not None and master_video_src.is_file():
        shutil.copy2(master_video_src, master_dest)
    elif not master_dest.exists():
        master_dest.write_bytes(b"")

    if preview_video_src is not None and preview_video_src.is_file():
        shutil.copy2(preview_video_src, preview_dest)
    elif not preview_dest.exists():
        preview_dest.write_bytes(b"")

    if system_audio_src is not None and system_audio_src.is_file():
        shutil.copy2(system_audio_src, sys_audio_dest)
    elif not sys_audio_dest.exists():
        sys_audio_dest.write_bytes(b"")

    if narration_audio_src is not None and narration_audio_src.is_file():
        shutil.copy2(narration_audio_src, nar_audio_dest)
    elif not nar_audio_dest.exists():
        nar_audio_dest.write_bytes(b"")

    for png in screenshots or []:
        if png.is_file():
            shutil.copy2(png, screenshots_dir / png.name)

    for thumb in thumbnails or []:
        if thumb.is_file():
            shutil.copy2(thumb, thumbnails_dir / thumb.name)

    chapter_list = chapters or [ChapterMarker(0.0, "Intro", f"HorneroOS {scenario}")]
    (bundle_dir / "chapters.json").write_text(
        format_chapters_json(chapter_list), encoding="utf-8"
    )
    (bundle_dir / "chapters.txt").write_text(
        format_chapters_txt(chapter_list), encoding="utf-8"
    )
    (bundle_dir / "subtitles.srt").write_text(
        format_subtitles_srt(chapter_list, total_duration_seconds=duration_seconds),
        encoding="utf-8",
    )
    (bundle_dir / "subtitles.vtt").write_text(
        format_subtitles_vtt(chapter_list, total_duration_seconds=duration_seconds),
        encoding="utf-8",
    )
    (bundle_dir / "project.kdenlive").write_text(
        build_kdenlive_xml(
            scenario=scenario,
            width=width,
            height=height,
            fps=fps,
            duration_seconds=duration_seconds,
            chapters=chapter_list,
        ),
        encoding="utf-8",
    )

    checksums: dict[str, str] = {}
    for file_path in sorted(bundle_dir.rglob("*")):
        if file_path.is_file() and file_path.name != "manifest.json":
            rel = file_path.relative_to(bundle_dir).as_posix()
            checksums[rel] = _sha256(file_path)

    manifest: dict[str, Any] = {
        "schema_version": "hornero-studio-bundle/v1",
        "hornero_version": hornero_version,
        "commit_sha": commit_sha,
        "scenario": scenario,
        "edition": edition,
        "image_profile": image_profile,
        "resolution": {"width": width, "height": height},
        "fps": fps,
        "duration_seconds": duration_seconds,
        "checksums": checksums,
    }
    (bundle_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    return bundle_dir
