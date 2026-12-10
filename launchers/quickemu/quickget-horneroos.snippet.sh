#!/usr/bin/env bash
# Upstream quickget patch snippet for quickemu-project/quickemu
# (tracked in https://github.com/quickemu-project/quickemu/pull/1998).
# Dynamically resolves the latest signed x86_64 ISO URL and SHA-256 from
# HorneroOS/website/src/data/download.json (currently HorneroOS v0.3.0).
# shellcheck disable=SC2034,SC2317

# 1) Add `horneroos` in alphabetical order inside os_support():
os_support_horneroos_entry() {
  echo "horneroos"
}

# 2) Add inside os_info() case statement:
os_info_horneroos() {
  case "${1:-horneroos}" in
    horneroos)
      INFO="HorneroOS|-|https://www.horneroos.com/|Arch-based Wayland workstation distribution featuring Hyprland, Niri, and Quickshell with Desktop, Studio, and Gaming editions."
      ;;
  esac
}

# 3) Add release & download functions in quickget:
releases_horneroos() {
  echo "latest"
}

get_horneroos() {
  local HASH=""
  local JSON=""
  local URL=""
  JSON="$(web_pipe "https://raw.githubusercontent.com/HorneroOS/website/main/src/data/download.json")"
  URL="$(echo "${JSON}" | jq -r '.iso.url')"
  HASH="$(echo "${JSON}" | jq -r '.iso.sha256')"
  echo "${URL} ${HASH}"
}
