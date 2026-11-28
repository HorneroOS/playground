# Demo Fixtures Provenance & Synthetic Data Policy

All files under `demo/fixtures/` are **100% synthetic local sample assets** authored solely for HorneroOS Playground sessions, Screenshot Factory runs, and YouTube Demo Studio recordings.

## What Is Synthetic
- `sample-project/README.md` & `sample-project/app.py`: Local diagnostic script printing environment metadata (`XDG_CURRENT_DESKTOP`, `XDG_SESSION_TYPE`) with no external API calls.
- `studio-notes/session-plan.md`: Local markdown stage checklist used to demonstrate note-taking and split-window layouts.
- `terminal-demos/hornero-tour.sh`: Local shell tour script for clean terminal recordings.

## What Is Real (Runtime Guest Services)
When booted inside an official HorneroOS QCOW2 VM, the following binaries and IPC endpoints are **real system services** from the HorneroOS release image (never mocked by fixtures):
- **Compositors:** `Hyprland`, `niri`
- **Desktop Shell & IPC:** `quickshell` (`qs ipc call notifs ...`)
- **System CLI:** `horneroctl`
- **Audio & Video:** `pipewire`, `wireplumber`, `xdg-desktop-portal-wlr` / `xdg-desktop-portal-hyprland`

## Prohibited Content Guarantee
- Zero real user emails, tokens, passwords, SSH keys, or API secrets.
- Zero lorem ipsum placeholder text.
- Zero external third-party URLs required for offline VM execution.
