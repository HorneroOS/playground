from __future__ import annotations

import json
import struct
import subprocess
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

import pytest
import yaml

from hornero_playground.config import ALLOWED_DISPLAY_PROFILES
from hornero_playground.factory import (
    DimensionMismatchError,
    process_screenshot_batch,
    read_png_dimensions,
    verify_screenshot_dimensions,
)
from hornero_playground.kdenlive import (
    ChapterMarker,
    export_scenario_bundle,
)
from hornero_playground.recording import (
    RECORDING_PROFILES,
    MediaValidationError,
    validate_media_file,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _write_solid_png(path: Path, width: int, height: int) -> None:
    """Create a real valid PNG file with exact native IHDR dimensions via stdlib zlib."""

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    raw_row = b"\x00" + (b"\x10\x20\x30" * width)
    compressed = zlib.compress(raw_row * height, level=1)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    payload = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", compressed)
        + chunk(b"IEND", b"")
    )
    path.write_bytes(payload)


def test_display_and_image_profiles_contracts() -> None:
    disp_json = json.loads(
        (REPO_ROOT / "profiles/display-profiles.json").read_text(encoding="utf-8")
    )
    disp_yaml = yaml.safe_load(
        (REPO_ROOT / "profiles/display-profiles.yaml").read_text(encoding="utf-8")
    )
    expected_display = {"hd", "fhd", "qhd", "uhd4k", "ultrawide", "vertical", "custom"}
    assert set(disp_json["profiles"].keys()) == expected_display
    assert set(disp_yaml["profiles"].keys()) == expected_display
    assert set(ALLOWED_DISPLAY_PROFILES) == expected_display
    assert disp_json["profiles"]["fhd"]["width"] == 1920
    assert disp_json["profiles"]["fhd"]["height"] == 1080

    img_json = json.loads((REPO_ROOT / "profiles/image-profiles.json").read_text(encoding="utf-8"))
    expected_image = {"standard-vm", "public-playground", "presenter", "qa", "screenshot", "video"}
    assert set(img_json["profiles"].keys()) == expected_image
    assert img_json["base_release_source"] == "HorneroOS/installer"
    for prof in img_json["profiles"].values():
        assert prof["base_artifact"] == "horneroos-base-x86_64.qcow2"


def test_screenshot_factory_catalog_and_native_png_verification(tmp_path: Path) -> None:
    catalog_path = REPO_ROOT / "factory/screenshots.json"
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    assert catalog["release"] == "0.2.0"
    scenarios = catalog["scenarios"]
    assert len(scenarios) >= 20

    valid_website_routes = {
        "/",
        "/apps",
        "/chromatic",
        "/companion",
        "/desktop",
        "/editions",
        "/extensions",
        "/gaming",
        "/greeter",
        "/install",
        "/install/arch",
        "/layouts",
        "/modes",
        "/releases",
        "/roots",
        "/search",
        "/showroom",
        "/studio",
        "/terminals",
        "/themes",
        "/try",
        "/wallpapers",
        "/welcome",
        "/why-horneroos",
        "/docs/desktop/compositors/",
        "/docs/desktop/control-center/",
        "/docs/desktop/horneroctl/",
        "/docs/desktop/popups-and-motion/",
        "/docs/desktop/shortcuts/",
        "/docs/getting-started/try-horneroos/",
    }

    ids = [s["id"] for s in scenarios]
    assert len(ids) == len(set(ids))
    for item in scenarios:
        assert item["release"] == "0.2.0"
        assert item["display_profile"] == "fhd"
        assert (item["width"], item["height"]) == (1920, 1080)
        assert "en" in item["captions"] and "es" in item["captions"]
        assert "en" in item["alt_text"] and "es" in item["alt_text"]
        assert item["readiness_conditions"]
        dest = item["website_destination"]
        assert dest.startswith("/")
        base_route = dest.split("#", 1)[0]
        assert base_route in valid_website_routes, f"Unverified website route: {dest}"
        assert not base_route.startswith(("/features/", "/editions/"))

    # Test real 1920x1080 PNG passes and generates SHA-256 + WebP/thumb + manifest
    input_dir = tmp_path / "raw"
    output_dir = tmp_path / "dist"
    input_dir.mkdir()
    first_png = input_dir / scenarios[0]["output_filename"]
    _write_solid_png(first_png, 1920, 1080)
    assert read_png_dimensions(first_png) == (1920, 1080)
    verify_screenshot_dimensions(first_png, 1920, 1080)

    manifest = process_screenshot_batch(catalog_path, input_dir, output_dir, strict=False)
    assert manifest["count"] == 1
    entry = manifest["screenshots"][0]
    assert len(entry["sha256"]) == 64
    assert (output_dir / "screenshot-manifest.json").is_file()
    assert "thumbnail" in entry["derivatives"]

    # Reject mismatched 1280x720 PNG (zero silent upscaling!)
    bad_png = input_dir / "bad-upscale.png"
    _write_solid_png(bad_png, 1280, 720)
    with pytest.raises(DimensionMismatchError):
        verify_screenshot_dimensions(bad_png, 1920, 1080)


def test_demo_scenarios_catalog_and_synthetic_fixtures() -> None:
    catalog = json.loads((REPO_ROOT / "demo/scenarios/catalog.json").read_text(encoding="utf-8"))
    scenarios = catalog["scenarios"]
    expected_ids = {
        "introducing-horneroos",
        "installing-and-exploring",
        "first-flight",
        "personalize-desktop",
        "hornero-apps",
        "ai-native-workstation",
        "meet-companion",
        "creative-studio",
        "extensions-marketplace",
        "release-highlights",
    }
    assert {s["id"] for s in scenarios} == expected_ids
    for s in scenarios:
        assert s["recording_profile"] in RECORDING_PROFILES
        assert s["readiness_assertions"]
        assert s["chapter_markers"]
        for rel_fixture in s["fixtures"]:
            fixture_path = REPO_ROOT / rel_fixture
            assert fixture_path.is_file(), f"Missing fixture: {rel_fixture}"
            text = fixture_path.read_text(encoding="utf-8").lower()
            assert "lorem ipsum" not in text

    assert (REPO_ROOT / "demo/fixtures/FIXTURES-PROVENANCE.md").is_file()


def test_ffmpeg_and_ffprobe_recording_validation(tmp_path: Path) -> None:
    assert len(RECORDING_PROFILES) == 6

    clip_60 = tmp_path / "clip-1080p60.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=1920x1080:rate=60:duration=1",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(clip_60),
        ],
        check=True,
    )
    res = validate_media_file(clip_60, "youtube-fhd")
    assert res.width == 1920
    assert res.height == 1080
    assert res.avg_fps >= 58.0

    # Refuse 24fps clip when claiming youtube-fhd 60fps
    clip_24 = tmp_path / "clip-1080p24.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=1920x1080:rate=24:duration=1",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(clip_24),
        ],
        check=True,
    )
    with pytest.raises(MediaValidationError, match="FPS below threshold"):
        validate_media_file(clip_24, "youtube-fhd")

    # Refuse 720p clip for 1080p profile
    clip_720 = tmp_path / "clip-720p60.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=1280x720:rate=60:duration=1",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(clip_720),
        ],
        check=True,
    )
    with pytest.raises(MediaValidationError, match="Resolution mismatch"):
        validate_media_file(clip_720, "youtube-fhd")


def test_kdenlive_project_and_canonical_bundle_layout(tmp_path: Path) -> None:
    sample_png = tmp_path / "hero.png"
    _write_solid_png(sample_png, 1920, 1080)
    sample_thumb = tmp_path / "hero-thumb.png"
    _write_solid_png(sample_thumb, 640, 360)

    chapters = [
        ChapterMarker(0.0, "Intro", "Introduce HorneroOS"),
        ChapterMarker(15.0, "Quickshell & Hyprland", "Explore workspace shortcuts"),
        ChapterMarker(42.0, "Try in Playground", "Launch local or browser VM"),
    ]
    bundle_dir = export_scenario_bundle(
        output_parent_dir=tmp_path,
        scenario="introducing-horneroos",
        edition="desktop",
        image_profile="video",
        width=1920,
        height=1080,
        fps=60,
        duration_seconds=60.0,
        chapters=chapters,
        screenshots=[sample_png],
        thumbnails=[sample_thumb],
        hornero_version="2026.10",
        commit_sha="956b58e",
    )

    assert bundle_dir.name == "hornero-introducing-horneroos"
    for rel in (
        "recordings/desktop-master.mkv",
        "recordings/desktop-preview.mp4",
        "audio/system.flac",
        "audio/narration.flac",
        "screenshots/hero.png",
        "thumbnails/hero-thumb.png",
        "chapters.json",
        "chapters.txt",
        "subtitles.srt",
        "subtitles.vtt",
        "project.kdenlive",
        "manifest.json",
    ):
        assert (bundle_dir / rel).is_file(), f"Missing canonical bundle file: {rel}"

    chapters_txt = (bundle_dir / "chapters.txt").read_text(encoding="utf-8")
    assert "00:00 Intro" in chapters_txt
    assert "00:15 Quickshell & Hyprland" in chapters_txt
    assert "WEBVTT" in (bundle_dir / "subtitles.vtt").read_text(encoding="utf-8")
    srt_text = (bundle_dir / "subtitles.srt").read_text(encoding="utf-8")
    assert "00:00:00,000 --> 00:00:15,000" in srt_text

    manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["hornero_version"] == "2026.10"
    assert manifest["commit_sha"] == "956b58e"
    assert manifest["fps"] == 60
    assert manifest["resolution"] == {"width": 1920, "height": 1080}
    assert "project.kdenlive" in manifest["checksums"]

    xml_text = (bundle_dir / "project.kdenlive").read_text(encoding="utf-8")
    root = ET.fromstring(xml_text)
    assert root.tag == "mlt"
    assert root.find("profile") is not None
    producers = root.findall("producer")
    playlists = root.findall("playlist")
    tractors = root.findall("tractor")
    assert len(producers) >= 5
    assert len(playlists) >= 4
    assert len(tractors) == 1
    assert "recordings/desktop-master.mkv" in xml_text
    assert "audio/system.flac" in xml_text
    assert "audio/narration.flac" in xml_text
    assert "HorneroOS Intro" in xml_text
    assert "HorneroOS Outro" in xml_text
