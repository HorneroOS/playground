from __future__ import annotations

import json
from pathlib import Path

from hornero_playground.config import ALLOWED_DISPLAY_PROFILES, ALLOWED_EDITIONS

REPO_ROOT = Path(__file__).resolve().parents[1]

EXPECTED_NESTS = (
    "cozy-desktop",
    "kawaii-desktop",
    "signal-night",
    "professional-light",
    "studio",
    "gaming",
)
ALLOWED_PERSONALITIES = {"cozy", "signal", "kawaii", "quiet", "neo", "arcade"}
ALLOWED_EXPERIENCE_MODES = {"focus", "everyday", "signal", "gaming", "studio"}
ALLOWED_WORKSPACE_FACES = {"plate", "morph", "trace", "cockpit", "minimal"}

CORE_NEST_KEYS = (
    "schemaVersion",
    "id",
    "name",
    "author",
    "license",
    "description",
    "personality",
    "theme",
    "chromatic",
    "layoutPreset",
    "experienceMode",
    "workspaceFace",
    "wallpaper",
    "recommendedExtensions",
)


def test_display_profiles_shell_200_showcase_alignment() -> None:
    disp = json.loads((REPO_ROOT / "profiles/display-profiles.json").read_text(encoding="utf-8"))
    assert disp["shell_alignment"] == "2.0.0"

    showcase = disp["showcase_resolutions"]
    assert showcase["fhd"]["display_profile"] == "fhd"
    assert (showcase["fhd"]["width"], showcase["fhd"]["height"]) == (1920, 1080)
    assert showcase["fhd"]["scale"] == 1.0

    assert showcase["vm"]["display_profile"] == "custom"
    assert (showcase["vm"]["width"], showcase["vm"]["height"]) == (1280, 800)
    assert showcase["vm"]["scale"] == 1.0

    presets = disp["profiles"]["custom"]["recommended_presets"]
    assert any(p["id"] == "vm-wxga" and p["width"] == 1280 and p["height"] == 800 for p in presets)


def test_image_profiles_honest_release_and_showcase_alignment() -> None:
    raw = (REPO_ROOT / "profiles/image-profiles.json").read_text(encoding="utf-8")
    assert "/home/" not in raw
    assert "http://" not in raw

    img = json.loads(raw)
    rel = img["release_alignment"]
    assert rel["published_image_release"] == "v0.2.0"
    assert rel["published_artifacts"]["status"] == "signed-published"
    assert rel["aur_desktop_packages"]["hornero-shell"] == "2.0.0"
    assert rel["aur_desktop_packages"]["hornero-config"] == "0.12.0"
    assert rel["aur_desktop_packages"]["horneroctl"] == "0.2.10"
    assert rel["next_candidate"]["manifest"] == "v0.2.1"
    assert rel["next_candidate"]["iso_published"] is False

    for prof_id in ("standard-vm", "presenter", "qa"):
        assert img["profiles"][prof_id]["vm_default_resolution"] == {"width": 1280, "height": 800}

    for prof_id in ("screenshot", "video"):
        prof = img["profiles"][prof_id]
        assert prof["showcase_resolutions"] == ["1920x1080", "1280x800"]
        assert (REPO_ROOT / prof["nests_catalog"]).is_file()


def test_playground_nests_catalog_contracts_and_config_parity() -> None:
    raw = (REPO_ROOT / "profiles/nests.json").read_text(encoding="utf-8")
    assert "/home/" not in raw
    assert "http://" not in raw

    catalog = json.loads(raw)
    assert catalog["schema_version"] == "hornero-playground-nests/v1"
    assert catalog["nest_schema_version"] == 1
    assert catalog["shell_min_version"] == "2.0.0"
    assert catalog["config_min_version"] == "0.12.0"
    assert catalog["default_nest"] == "cozy-desktop"
    assert catalog["showcase_resolutions"] == ["1920x1080", "1280x800"]

    nests = catalog["nests"]
    assert tuple(nests.keys()) == EXPECTED_NESTS

    for nest_id, entry in nests.items():
        assert entry["schemaVersion"] == 1
        assert entry["id"] == nest_id
        assert entry["personality"] in ALLOWED_PERSONALITIES
        assert entry["experienceMode"] in ALLOWED_EXPERIENCE_MODES
        assert entry["workspaceFace"] in ALLOWED_WORKSPACE_FACES
        assert entry["edition"] in ALLOWED_EDITIONS
        assert entry["display_profile"] in ALLOWED_DISPLAY_PROFILES
        assert entry["vm_resolution"] == {"width": 1280, "height": 800}
        assert entry["apply_command"] == f"horneroctl nest apply {nest_id} --yes"
        assert len(entry["recommendedExtensions"]) == len(set(entry["recommendedExtensions"]))

    sibling_nests_dir = REPO_ROOT.parent / "config/profiles/nests"
    if sibling_nests_dir.is_dir():
        for nest_id in EXPECTED_NESTS:
            upstream_path = sibling_nests_dir / f"{nest_id}.json"
            upstream = json.loads(upstream_path.read_text(encoding="utf-8"))
            for key in CORE_NEST_KEYS:
                assert nests[nest_id][key] == upstream[key], (
                    f"profiles/nests.json[{nest_id!r}][{key!r}] diverged from config"
                )
