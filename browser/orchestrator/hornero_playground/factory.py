"""Official HorneroOS Screenshot Factory: native PNG IHDR verification & derivatives."""

from __future__ import annotations

import hashlib
import json
import shutil
import struct
import subprocess
from pathlib import Path
from typing import Any

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class DimensionMismatchError(ValueError):
    """Raised when a captured PNG's native IHDR dimensions do not match its profile."""


def read_png_dimensions(path: Path) -> tuple[int, int]:
    """Read exact native (width, height) pixels directly from the PNG IHDR chunk."""
    if not path.is_file():
        raise FileNotFoundError(f"PNG file not found: {path}")
    with path.open("rb") as handle:
        header = handle.read(24)
    if len(header) < 24 or header[:8] != PNG_SIGNATURE or header[12:16] != b"IHDR":
        raise ValueError(f"Not a valid PNG IHDR file: {path}")
    width, height = struct.unpack(">II", header[16:24])
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid PNG dimensions {width}x{height} in {path}")
    return (int(width), int(height))


def verify_screenshot_dimensions(
    path: Path, expected_width: int, expected_height: int
) -> tuple[int, int]:
    """Assert native PNG pixels strictly equal expected dimensions (zero silent upscaling)."""
    actual_w, actual_h = read_png_dimensions(path)
    if actual_w != expected_width or actual_h != expected_height:
        raise DimensionMismatchError(
            f"Screenshot {path.name} native resolution {actual_w}x{actual_h} != "
            f"expected {expected_width}x{expected_height} (upscaling is forbidden)"
        )
    return (actual_w, actual_h)


def sha256_file(path: Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def generate_derivatives(
    png_path: Path,
    derivatives_dir: Path,
    *,
    thumbnail_width: int = 640,
) -> dict[str, Any]:
    """Generate WebP and thumbnail derivatives without upscaling."""
    width, height = read_png_dimensions(png_path)
    derivatives_dir.mkdir(parents=True, exist_ok=True)
    stem = png_path.stem
    webp_path = derivatives_dir / f"{stem}.webp"
    thumb_png_path = derivatives_dir / f"{stem}-thumb.png"
    thumb_w = min(width, thumbnail_width)
    thumb_h = max(1, round(height * (thumb_w / width)))

    generated: dict[str, Any] = {}
    pil_ok = False
    try:
        from PIL import Image

        with Image.open(png_path) as img:
            img.save(webp_path, format="WEBP", quality=90, method=4)
            resized = img.resize((thumb_w, thumb_h), Image.Resampling.LANCZOS)
            resized.save(thumb_png_path, format="PNG", optimize=True)
        pil_ok = True
    except Exception:
        pil_ok = False

    if not pil_ok:
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg:
            subprocess.run(
                [ffmpeg, "-y", "-v", "error", "-i", str(png_path), str(webp_path)],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            subprocess.run(
                [
                    ffmpeg,
                    "-y",
                    "-v",
                    "error",
                    "-i",
                    str(png_path),
                    "-vf",
                    f"scale={thumb_w}:{thumb_h}",
                    str(thumb_png_path),
                ],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

    if webp_path.is_file():
        generated["webp"] = {
            "path": webp_path.name,
            "sha256": sha256_file(webp_path),
            "width": width,
            "height": height,
        }
    if thumb_png_path.is_file():
        tw, th = read_png_dimensions(thumb_png_path)
        generated["thumbnail"] = {
            "path": thumb_png_path.name,
            "sha256": sha256_file(thumb_png_path),
            "width": tw,
            "height": th,
        }
    return generated


def process_screenshot_batch(
    catalog_path: Path,
    input_dir: Path,
    output_dir: Path,
    *,
    strict: bool = True,
) -> dict[str, Any]:
    """Verify native PNG captures against declarative screenshot catalog and emit manifest."""
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    scenarios = catalog.get("scenarios", [])
    screenshots_out = output_dir / "screenshots"
    thumbnails_out = output_dir / "thumbnails"
    screenshots_out.mkdir(parents=True, exist_ok=True)
    thumbnails_out.mkdir(parents=True, exist_ok=True)

    entries: list[dict[str, Any]] = []
    for item in scenarios:
        filename = item["output_filename"]
        src = input_dir / filename
        if not src.is_file():
            if strict:
                raise FileNotFoundError(f"Missing screenshot capture for {item['id']}: {src}")
            continue

        expected_w = int(item["width"])
        expected_h = int(item["height"])
        verify_screenshot_dimensions(src, expected_w, expected_h)

        dest = screenshots_out / filename
        if src.resolve() != dest.resolve():
            shutil.copy2(src, dest)

        derivatives = generate_derivatives(dest, thumbnails_out)
        entries.append(
            {
                "id": item["id"],
                "release": item["release"],
                "edition": item["edition"],
                "layout": item["layout"],
                "theme": item["theme"],
                "display_profile": item["display_profile"],
                "width": expected_w,
                "height": expected_h,
                "scale": item.get("scale", 1.0),
                "output_filename": filename,
                "sha256": sha256_file(dest),
                "captions": item.get("captions", {}),
                "alt_text": item.get("alt_text", {}),
                "website_destination": item.get("website_destination", ""),
                "derivatives": derivatives,
            }
        )

    manifest = {
        "schema_version": "hornero-screenshot-manifest/v1",
        "release": catalog.get("release", "2026.10"),
        "count": len(entries),
        "screenshots": entries,
    }
    manifest_path = output_dir / "screenshot-manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest
