# HorneroOS Playground

Official local VM launchers, browser-demo streaming stack, ephemeral KVM session orchestrator, and cloud Infrastructure-as-Code for trying **HorneroOS** without modifying your host disk.

> **Product truth:** HorneroOS (`x86_64` Arch-based) runs **Hyprland**, **Niri**, and **Quickshell (Qt 6)** across `desktop`, `studio`, and `gaming` editions. Every Playground path boots the real HorneroOS `x86_64` userspace and compositor stack — never a mocked JavaScript desktop or a forked installer. HorneroOS is daily-driven in production across physical machines alongside full UEFI and Legacy BIOS KVM validation.

---

## 3 Ways to Try HorneroOS

| Tier | How It Works | Best For | Graphics & Audio Reality |
|---|---|---|---|
| **1. Local VM Launchers** (`launchers/`) | 1-command **QEMU/KVM** (`VirGL`), **Quickemu**, **libvirt** (`virt-manager` / GNOME Boxes), plus **VMware**, **VirtualBox**, and **macOS UTM** | Full 60 FPS desktop UX at **zero infrastructure cost** | Native KVM + VirGL (`virtio-vga-gl`) gives hardware-accelerated Hyprland, Niri, and Quickshell + PipeWire audio. VirtualBox and Apple Silicon UTM (`x86_64` TCG) fall back to software rendering. |
| **2. Ephemeral Browser Playground** (`browser/` + `infra/`) | Self-hosted or cloud KVM sessions from a read-only QCOW2 base + per-visitor CoW overlay (`15 min` TTL) streamed over **WebRTC** (primary) or **noVNC** (fallback) | Zero-install instant evaluation in a web browser | **WebRTC** streams 60 FPS Wayland + PipeWire Opus audio. **noVNC** (`wayvnc` + `websockify`) is silent and degraded on compositor animations. |
| **3. DistroSea Listing** (`distributions/`) | Third-party browser VM queue booting the official HorneroOS Live ISO over `noVNC` | Organic zero-infrastructure discovery | No audio, no 3D VirGL acceleration, queue waits, and automated timeouts. Treat as a discovery funnel, not the flagship experience. |

---

## Architecture & Ecosystem Boundaries

`HorneroOS/playground` owns **delivery and runtime infrastructure only**, reusing upstream repositories without duplicating package pins or QA harnesses:

```text
HorneroOS/hornero    ──▶ editions/catalogue.yaml, horneroctl
HorneroOS/installer  ──▶ installer.lock.yaml, live ISO & canonical base QCOW2
HorneroOS/qa         ──▶ QEMU/KVM + VirGL/OVMF + MemoryMax cgroup conventions
HorneroOS/config     ──▶ hardware-neutral Hyprland/Niri defaults (never polluted with VM hacks)
HorneroOS/shell      ──▶ Quickshell Notifs DND IPC (qs ipc call notifs enableDnd|disableDnd)
         │
         ▼
HorneroOS/playground
 ├── launchers/      ──▶ QEMU/KVM, libvirt, Quickemu, UTM, VirtualBox, VMware
 ├── demo/           ──▶ Ephemeral demo guest overlay + hornero-presenter CLI
 ├── distributions/  ──▶ DistroSea submission dossier
 ├── browser/        ──▶ Stdlib Python KVM session orchestrator + WebRTC/noVNC + web client
 └── infra/          ──▶ Terraform/OpenTofu modules (Hetzner dedicated primary, GCP nested KVM burst)
```

- **Zero duplication with `HorneroOS/installer`:** `playground` does not maintain a separate `pacman`/AUR package lock. It boots ISOs or QCOW2 images built from `HorneroOS/installer`.
- **Zero duplication with `HorneroOS/qa`:** `launchers/qemu/hornero-vm-run.sh` and `browser/orchestrator/` mirror `qa`'s `NativeEngine` conventions (`q35`, OVMF 4M split flash, `virtio-vga` / `virtio-vga-gl`, `systemd-run --user --scope -p MemoryMax=... -p MemorySwapMax=0`, `qemu-img create -b` CoW overlays) rather than forking `hornero-qa` probes or QMP test harnesses.
- **Static `HorneroOS/website` preserved:** The marketing website remains static on Vercel with strict `frame-ancestors 'none'` / `connect-src 'self'` CSP; the browser orchestrator runs on a dedicated origin (e.g. `playground.horneroos.com`).

---

## Local VM Quickstarts

### Option A: 1-Command QEMU/KVM (Linux, Recommended)

```bash
# Verify checksum and boot a QCOW2 image with auto-detected VirGL + KVM + ephemeral CoW overlay
./launchers/qemu/hornero-vm-run.sh \
  --image /path/to/horneroos.qcow2 \
  --verify-sha256 /path/to/horneroos.qcow2.sha256 \
  --ephemeral

# Or boot the official Live ISO (UEFI OVMF + VirtIO)
./launchers/qemu/hornero-vm-run.sh --iso /path/to/horneroos-2026.11-x86_64.iso

# Preview exact QEMU + systemd-run arguments without booting
./launchers/qemu/hornero-vm-run.sh --image /path/to/horneroos.qcow2 --dry-run
```

### Option B: Quickemu

HorneroOS is supported upstream in [`quickemu-project/quickemu#1998`](https://github.com/quickemu-project/quickemu/pull/1998):

```bash
quickget horneroos latest
quickemu --vm horneroos-latest.conf
```

Or boot the preinstalled Desktop QCOW2 directly with the local config template:

```bash
quickemu --vm launchers/quickemu/horneroos.conf
```

The reference `quickget` snippet is kept in [launchers/quickemu/quickget-horneroos.snippet.sh](launchers/quickemu/quickget-horneroos.snippet.sh).

### Option C: libvirt / `virt-manager` / GNOME Boxes

```bash
./launchers/libvirt/hornero-libvirt-import.sh \
  --name horneroos-playground \
  --image /var/lib/libvirt/images/horneroos.qcow2 \
  --gpu virgl
```

### Other Hypervisors

| Hypervisor | Script / Template | Honest Caveat |
|---|---|---|
| **VMware Workstation / Fusion** | [launchers/vmware/hornero-vmware-convert.sh](launchers/vmware/hornero-vmware-convert.sh) | Enable `svga.enable3d = "TRUE"` (`vmwgfx`); set `QSG_RHI_BACKEND=opengl` (or `software`) if Quickshell stalls on dmabuf. |
| **Oracle VirtualBox** | [launchers/virtualbox/hornero-vbox-import.sh](launchers/virtualbox/hornero-vbox-import.sh) | **3D Acceleration is explicitly disabled** (`VMSVGA` + 3D breaks Hyprland/Niri). Uses `LIBGL_ALWAYS_SOFTWARE=1` + `QT_QUICK_BACKEND=software`. |
| **macOS UTM** | [launchers/utm/build-utm-bundle.sh](launchers/utm/build-utm-bundle.sh) | `x86_64` on Apple Silicon (`arm64`) runs under **QEMU TCG software CPU emulation** and is noticeably slow. |

---

## Demo Overlay & Presenter Mode

For live demos, conference talks, and clean screen recordings:

- **Apply ephemeral demo guest defaults** (autologin `hornero`, idle lock disabled, VM GPU env hook `20-hornero-vm-gpu.conf`, curated `/home/hornero/Workspace`):
  ```bash
  ./demo/apply-demo-overlay.sh --target-root /mnt/hornero-guest
  ```
- **Toggle Presenter Mode** inside a running HorneroOS session (wraps `qs ipc call notifs enableDnd` / `disableDnd`, saves prior DND state, and prints 1280x800 / 1920x1080 capture guidance):
  ```bash
  ./demo/hornero-presenter on
  ./demo/hornero-presenter status
  ./demo/hornero-presenter off
  ```

---

## Browser Self-Hosting Quickstart

The browser orchestrator (`browser/orchestrator/hornero_playground`) is pure Python 3.12+ stdlib with zero external runtime dependencies.

```bash
# Development / dry-run verification (no KVM required)
python3 -m hornero_playground \
  --host 127.0.0.1 \
  --port 8080 \
  --dry-run \
  --base-image /var/lib/hornero/horneroos.qcow2

# Production container stack (orchestrator + coturn + optional noVNC fallback)
docker compose -f browser/streaming/docker-compose.yml up -d
```

See [browser/streaming/webrtc/README.md](browser/streaming/webrtc/README.md) for the primary 60 FPS PipeWire + WebRTC pipeline and [infra/terraform/hetzner/README.md](infra/terraform/hetzner/README.md) for bare-metal provisioning.

---

## Ephemeral KVM Hosting Cost Math (Conservative Pre-Benchmark Estimates)

Each active HorneroOS desktop session needs **2–4 vCPU threads and 4 GiB RAM** (`4096 MiB` guest + `1200 MiB` VirGL cgroup headroom). After accounting for **20% host/orchestrator/VirGL overhead**, a **<= 1.0x CPU oversubscription ceiling**, WebRTC encoding overhead, startup bursts, and 1 Presenter reservation slot per node, conservative capacity is materially lower than raw RAM/CPU division—and CPU-only `llvmpipe` hosts drop to **~2–4 smooth sessions** on 16–20 threads.

> **Validation status:** `locally_benchmarked_slots = null` (pending real multi-VM benchmarks) · `production_validated_slots = 0` (`NOT YET VALIDATED — no cloud provider selected`).

| Provider / Node | Specs | Monthly Price (excl. VAT/egress) | Theoretical Max | Conservative Est. (VirGL / llvmpipe) | Prod Validated | Cost / Conservative Slot |
|---|---|---|---|---|---|---|
| **Hetzner Dedicated `AX42`** *(Primary)* | Ryzen 7 PRO 8700GE (8c/16t + Radeon iGPU), 64 GiB DDR5 ECC, 2x512 GB NVMe | ~EUR 46–99/mo | 7 | **4** (~4–6 VirGL / 2–4 CPU-only) | `0` (unvalidated) | ~EUR 11.50–24.75 |
| **Hetzner Dedicated `EX44`** *(CPU-heavy / iGPU)* | Core i5-13500 (14c/20t), 64 GiB DDR4, 2x512 GB NVMe | EUR 59/mo | 9 | **6** VirGL / **3** (~2–4) `llvmpipe` | `0` (unvalidated) | ~EUR 9.83 (VirGL) |
| **GCP Nested KVM `n2-standard-16`** *(Burst Only)* | 16 vCPU, 64 GiB RAM (`enable_nested_virtualization = true`, no GPU) | ~$567/mo on-demand (~$0.08–$0.31/hr Spot) | 7 | **2** (`llvmpipe` + L1->L2 tax) | `0` (unvalidated) | ~$283.50 on-demand |
| **AWS Bare Metal `c7i.metal-24xl`** *(Not recommended)* | 96 vCPU, 192 GiB RAM (no GPU) | ~$3,127/mo on-demand | 36 | **17** (`llvmpipe` CPU-only) | `0` (unvalidated) | ~$183.94 |

---

## Honest Limitations

1. **No client-side WASM `x86_64` Wayland desktop:** `v86`/`WebVM` are 32-bit or non-KMS userland; `v86_64` lacks VirGL and cannot run Arch + Hyprland/Niri + Quickshell interactively in-browser.
2. **Physical hardware vs. virtualized Playground sessions:** HorneroOS (`desktop`, `studio`, `gaming`) is daily-driven in production on physical machines alongside full UEFI and Legacy BIOS KVM validation; however, Playground sessions run on virtualized QEMU/KVM hardware and do not certify an arbitrary visitor's bare-metal GPU, Wi-Fi, or audio peripherals.
3. **Egress & abuse controls:** Browser sessions default to `netdev user,restrict=on` (isolated guest networking) with per-IP sliding-window rate limits, strict session TTLs, and optional Cloudflare Turnstile verification.
4. **Published artifact boundary:** The `v0.3.0` package wave is live on AUR (`hornero-shell 2.2.1-2`, `hornero-config 0.14.1-1`, `horneroctl-bin 1:0.3.1-1`, `hornero-greeter 1.6.0-1`, `hornero-greeter-greetd 0.5.0-1`), while the signed `v0.2.0` offline-capable Live ISO (`horneroos-2026.11-x86_64.iso`, `6.55 GiB` / `7.0 GB`) and preinstalled Desktop QCOW2 (`horneroos-0.2.0-desktop-qemu-x86_64.qcow2.zst`, `1.88 GiB` / `2.0 GB`) remain the current published VM/ISO images on Vercel Blob until the `v0.3.0` VM ISO/QCOW2 build completes. Inside any booted `v0.2.0` guest, run `yay -Syu` to pull the `v0.3.0` packages. Always verify `.sha256` and GPG signatures (`--verify-sha256` / `--verify-gpg`, key `FCFBEE43925AB5429362278AE59EAB44AA2498DC`) before booting downloaded artifacts.

---

## Development & Tests

```bash
python3 -m pytest -q
shellcheck launchers/*/*.sh launchers/quickemu/quickget-horneroos.snippet.sh demo/apply-demo-overlay.sh demo/hornero-presenter browser/streaming/webrtc/guest-stream-agent.sh browser/streaming/novnc/start-wayvnc-bridge.sh
```

Licensed under the [MIT License](LICENSE).
