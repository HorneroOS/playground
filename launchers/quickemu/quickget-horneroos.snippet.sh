#!/usr/bin/env bash
# Upstream quickget patch snippet for quickemu-project/quickemu.
# Copy the relevant entries into `quickget` when opening the upstream PR.
# Verified ISO metadata sourced from HorneroOS/website/src/data/download.json.
# shellcheck disable=SC2034,SC2317

# 1) Add `horneroos` in alphabetical order inside os_support():
os_support_horneroos_entry() {
  echo "horneroos"
}

# 2) Add inside os_info() case statement:
os_info_horneroos() {
  case "${1:-horneroos}" in
    horneroos)
      INFO="HorneroOS|Arch|hornero:hornero|https://www.horneroos.com/|Arch-based Wayland desktop with Hyprland, Niri, and Quickshell."
      ;;
  esac
}

# 3) Add release discovery function in quickget:
releases_horneroos() {
  local edition="${1:-desktop}"
  local version="2026.11-preview42"
  local iso="horneroos-${version}-x86_64.iso"
  local url="https://apvhgc6x8t0o0dzm.public.blob.vercel-storage.com/iso/${iso}"
  local sha256="9e494ab5f9783df6a5986385421ec0816b0033d3558d3323248a03e07f2e76a2"

  # Return edition-agnostic live ISO (HorneroOS Calamares selects desktop/studio/gaming)
  printf '%s %s %s %s\n' "$edition" "$version" "$url" "$sha256"
}
