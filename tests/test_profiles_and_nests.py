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
ALLOWED_WORKSPACE_FACES = {"plate", "morph", "trace", "cockpit", "minimal", "cozy", "pixel"}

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
    assert rel["aur_desktop_packages"]["hornero-shell"] == "2.2.1"
    assert rel["aur_desktop_packages"]["hornero-config"] == "0.14.1"
    assert rel["aur_desktop_packages"]["horneroctl"] == "0.3.1"
    assert rel["aur_desktop_packages"]["hornero-greeter"] == "1.6.0"
    assert rel["aur_desktop_packages"]["hornero-greeter-greetd"] == "0.5.0"
    assert rel["next_candidate"]["manifest"] == "v0.3.0"
    assert rel["next_candidate"]["package_wave_published"] is True
    assert rel["next_candidate"]["iso_published"] is False
    assert rel["next_candidate"]["qcow2_published"] is False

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
    assert catalog["config_min_version"] == "0.14.1"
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


def test_performance_profiles_catalog_and_cross_repo_parity() -> None:
    raw = (REPO_ROOT / "profiles/performance-profiles.json").read_text(encoding="utf-8")
    assert "/home/" not in raw
    assert "http://" not in raw

    catalog = json.loads(raw)
    assert catalog["schema_version"] == "hornero-playground-performance-profiles/v1"

    expected_profiles = (
        "balanced",
        "performance",
        "development",
        "studio",
        "gaming",
        "competitive-gaming",
        "battery",
    )
    profiles = catalog["profiles"]
    assert tuple(profiles.keys()) == expected_profiles
    assert profiles["balanced"]["default"] is True
    assert profiles["competitive-gaming"]["requires_reboot_for_eac"] is True
    assert profiles["development"]["systemd_slice"] == "app-agents.slice"

    slices = catalog["systemd_slices"]
    for slice_name in (
        "user.slice",
        "app-agents.slice",
        "app-models.slice",
        "app-studio.slice",
        "app-games.slice",
    ):
        assert slice_name in slices

    assert len(catalog["workstation_sysctls"]) == 9
    for item in catalog["workstation_sysctls"]:
        assert item["restore_command"].startswith("sudo sysctl -w ")

    sibling_scx = REPO_ROOT.parent / "config/system/scx/profiles.toml"
    if sibling_scx.is_file():
        import tomllib

        parsed = tomllib.loads(sibling_scx.read_text(encoding="utf-8"))
        for pid in expected_profiles:
            assert profiles[pid]["scx_scheduler"] == parsed["profiles"][pid]["scx_scheduler"]
            assert profiles[pid]["power_profile"] == parsed["profiles"][pid]["power_profile"]
            assert profiles[pid]["gamemode"] == parsed["profiles"][pid]["gamemode"]

    sibling_catalogue = REPO_ROOT.parent / "hornero/editions/catalogue.yaml"
    if sibling_catalogue.is_file():
        import yaml

        cat = yaml.safe_load(sibling_catalogue.read_text(encoding="utf-8"))
        for pid in expected_profiles:
            assert profiles[pid]["systemd_slice"] == cat["performanceProfiles"][pid]["systemdSlice"]
            assert (
                profiles[pid]["requires_reboot_for_eac"]
                == cat["performanceProfiles"][pid]["requiresRebootForEac"]
            )
