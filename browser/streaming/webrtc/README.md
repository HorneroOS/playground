# WebRTC 60 FPS Wayland + PipeWire Streaming Architecture

HorneroOS Playground uses **WebRTC (VP8/H.264 video + PipeWire Opus audio)** as its primary browser transport because `noVNC`, `spice-html5`, Guacamole, and `KasmVNC` cannot deliver 60 FPS Wayland animations, PipeWire audio, or reliable Niri/Hyprland `Super` keybinds.

## Two Production Capture Topologies

### 1. Host-Side DMA-BUF Capture (Highest Fidelity — Recommended on Bare Metal)

- QEMU boots with `-device virtio-vga-gl` + `-display dbus` (or `egl-headless,gl=on`) backed by the host GPU render node (`/dev/dri/renderD*`, e.g. Hetzner `AX42` Ryzen iGPU).
- QEMU exports the guest scanout DMA-BUF over D-Bus and audio via `-audiodev pipewire`.
- A host-side GStreamer `webrtcbin` / WHIP worker encodes the DMA-BUF directly using host VA-API without duplicating encode CPU inside each guest, capturing early `hornero-greeter` boot frames as well as Hyprland and Niri.

### 2. In-Guest `xdg-desktop-portal` + `pipewiresrc` Agent (Simpler VM Isolation)

- Once the guest logs into Hyprland (`xdg-desktop-portal-hyprland`) or Niri (`xdg-desktop-portal-gnome`), `guest-stream-agent.sh` captures the PipeWire screencast node and PipeWire audio sink via `gst-launch-1.0` (`pipewiresrc` -> `vp8enc` + `opusenc` -> `webrtcbin`), traversing NAT through the `coturn` service in `browser/streaming/docker-compose.yml`.

## Verify Locally

```bash
./browser/streaming/webrtc/guest-stream-agent.sh --dry-run
```
