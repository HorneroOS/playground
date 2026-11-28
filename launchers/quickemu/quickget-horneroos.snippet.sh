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
  local version="2026.10-preview32"
  local iso="horneroos-${version}-x86_64.iso"
  local url="https://apvhgc6x8t0o0dzm.public.blob.vercel-storage.com/iso/${iso}"
  local sha256="b8cd0f8604bc69f7d2112fb8bccd97115d32d197e9c92c62e02faf5de6345aec"

  # Return edition-agnostic live ISO (HorneroOS Calamares selects desktop/studio/gaming)
  printf '%s %s %s %s\n' "$edition" "$version" "$url" "$sha256"
}
