# DistroSea Submission Dossier — HorneroOS

> **Official Contact Channel:** `contact@distrosea.com` (via [distrosea.com/contact/](https://distrosea.com/contact/); optional follow-up `@distrosea` on X after 7–10 days).
> **Complementary Upstream Channel:** Quickemu `quickget` support merged upstream ([`quickemu-project/quickemu#1998`](https://github.com/quickemu-project/quickemu/pull/1998): `quickget horneroos latest && quickemu --vm horneroos-latest.conf`).
> **Role in Playground Strategy:** Zero-cost instant browser preview over `noVNC`. Link visitors to `https://www.horneroos.com/try/` for 60 FPS VirGL + PipeWire audio evaluation via Quickemu or the preinstalled QCOW2 image.

---

## Distribution Metadata (Verified Live `v0.3.0`)

- **Distribution Name:** HorneroOS
- **Website:** `https://www.horneroos.com/`
- **Source Organization:** `https://github.com/HorneroOS`
- **Base:** Arch Linux (`x86_64`, Arch Archive snapshot `2026/12/09`)
- **Desktop / Compositor:** Hyprland (default on Live ISO) + Quickshell (`hornero-shell 2.2.1-2`) + `hornero-config 0.14.1-1` + `horneroctl-bin 1:0.3.1-1` + SDDM (`hornero-greeter 1.6.0-1`)
- **Official SVG Logo:**
  - Full mark: `https://raw.githubusercontent.com/HorneroOS/config/main/assets/brand/logo.svg`
  - Compact icon: `https://www.horneroos.com/favicon.svg`
- **Target Release:** `0.3.0` (`https://github.com/HorneroOS/hornero/releases/tag/v0.3.0`)
- **Signing Key Fingerprint:** `FCFBEE43925AB5429362278AE59EAB44AA2498DC`
- **Public GPG Key:** `https://raw.githubusercontent.com/HorneroOS/hornero/main/packaging/keys/hornero-release.pub.asc`

### Official Signed Live ISO (`x86_64`, `3.2 GB`)

- **Permanent Redirect URL (tracks latest release):**
  `https://www.horneroos.com/dl/iso`
- **Direct Versioned ISO URL:**
  `https://apvhgc6x8t0o0dzm.public.blob.vercel-storage.com/iso/horneroos-0.3.0-x86_64.iso`
- **ISO Size:** `3.01 GiB` (`3,234,332,672` bytes; `3.2 GB`)
- **SHA-256 Checksum:**
  `e080dfbd00b864cfda385cf476e7f58eb3c2aa569e8feff1b39642f30f2c7960`
- **Checksum File:**
  `https://apvhgc6x8t0o0dzm.public.blob.vercel-storage.com/iso/horneroos-0.3.0-x86_64.iso.sha256`
- **GPG Signature (`.sig`):**
  `https://apvhgc6x8t0o0dzm.public.blob.vercel-storage.com/iso/horneroos-0.3.0-x86_64.iso.sig`
- **Build Manifest:**
  `https://apvhgc6x8t0o0dzm.public.blob.vercel-storage.com/iso/horneroos-0.3.0-x86_64.iso.manifest.json`

### Official Preinstalled Desktop QCOW2 (`x86_64`, `2.0 GB` compressed)

- **Permanent Redirect URL:**
  `https://www.horneroos.com/dl/vm`
- **Direct QCOW2 URL (`.zst`):**
  `https://apvhgc6x8t0o0dzm.public.blob.vercel-storage.com/vm/horneroos-0.3.0-desktop-qemu-x86_64.qcow2.zst`
- **Compressed Size:** `1.83 GiB` (`1,960,576,614` bytes; `2.0 GB`)
- **SHA-256 Checksum:**
  `4d4341d0a187dd69888bb175f7ef9ff2874f925cd191ee70c1307975b0d553fe`
- **Checksum File:**
  `https://apvhgc6x8t0o0dzm.public.blob.vercel-storage.com/vm/horneroos-0.3.0-desktop-qemu-x86_64.qcow2.zst.sha256`
- **GPG Signature (`.sig`):**
  `https://apvhgc6x8t0o0dzm.public.blob.vercel-storage.com/vm/horneroos-0.3.0-desktop-qemu-x86_64.qcow2.zst.sig`

---

## Boot & Graphics Notes for DistroSea Operators

- **Boot Firmware:** Supports both UEFI (`systemd-boot`) and Legacy BIOS (`syslinux`).
- **Live Session Autologin:** Boots directly into `hornero-live` (`Session=hyprland.desktop`) via SDDM with idle sleep, blanking, and screen lock disabled (`hornero-live-session-setup`).
- **Safe Graphics for QEMU without 3D GPU (`noVNC`):**
  - On the **Live ISO**, select the built-in **"HorneroOS installer (UEFI, Safe Graphics)"** / **"Safe Graphics"** boot menu entry, which passes:
    ```text
    copytoram=n nomodeset WLR_RENDERER=pixman
    ```
  - Alternatively, the **Preinstalled Desktop QCOW2 (`2.0 GB`)** ships `hornero-vm-gpu-detect` as a `systemd` user environment generator and automatically detects `kvm`/`qemu` without a 3D render node (`/dev/dri/renderD*`), exporting `AQ_NO_MODIFIERS=1`, `LIBGL_ALWAYS_SOFTWARE=1`, `GALLIUM_DRIVER=llvmpipe`, and `QT_QUICK_BACKEND=software` with zero manual boot selection.
- **Recommended Minimum VM Resources:** `4096 MiB` RAM (`4 GiB`), `2–4` vCPUs.

---

## Ready-to-Send Email Template (`contact@distrosea.com`)

**To:** `contact@distrosea.com`
**Subject:** `Distribution Submission: HorneroOS v0.3.0 (Arch-based Wayland / Hyprland + Quickshell)`

```text
Hi DistroSea team,

I'd love to submit HorneroOS (v0.3.0) for inclusion on DistroSea.

HorneroOS is an open-source Arch Linux-based Wayland workstation distribution featuring Hyprland (default) and Niri, a custom Quickshell desktop shell (Hornero Shell), SDDM theming, and composable Desktop, Studio, and Gaming editions.

Listing details:
- Name: HorneroOS
- Version: 0.3.0 (x86_64)
- Homepage: https://www.horneroos.com/
- GitHub: https://github.com/HorneroOS
- Logo SVG: https://raw.githubusercontent.com/HorneroOS/config/main/assets/brand/logo.svg
- Compact Icon SVG: https://www.horneroos.com/favicon.svg
- Short description (for the DistroSea page):
  HorneroOS is an Arch Linux-based Wayland workstation distribution built around Hyprland and a custom Quickshell desktop shell. It offers cohesive themes, curated layout presets, and selectable Desktop, Studio, and Gaming editions from a single installer. Designed for everyday use, HorneroOS includes a live session with autologin and a graphical Calamares installer.

Download & verification (GPG-signed, key FCFBEE43925AB5429362278AE59EAB44AA2498DC):
- Live ISO (3.2 GB):
  https://apvhgc6x8t0o0dzm.public.blob.vercel-storage.com/iso/horneroos-0.3.0-x86_64.iso
- ISO SHA-256:
  e080dfbd00b864cfda385cf476e7f58eb3c2aa569e8feff1b39642f30f2c7960
- ISO .sha256 / .sig:
  https://apvhgc6x8t0o0dzm.public.blob.vercel-storage.com/iso/horneroos-0.3.0-x86_64.iso.sha256
  https://apvhgc6x8t0o0dzm.public.blob.vercel-storage.com/iso/horneroos-0.3.0-x86_64.iso.sig

Bonus option — Preinstalled Desktop QCOW2 (2.0 GB compressed, auto-detects no-3D QEMU):
- QCOW2 (.zst):
  https://apvhgc6x8t0o0dzm.public.blob.vercel-storage.com/vm/horneroos-0.3.0-desktop-qemu-x86_64.qcow2.zst
- QCOW2 SHA-256:
  4d4341d0a187dd69888bb175f7ef9ff2874f925cd191ee70c1307975b0d553fe

QEMU/KVM boot notes for no-3D environments:
- Both UEFI (systemd-boot) and Legacy BIOS (syslinux) are supported; recommended 4 GiB RAM and 2–4 vCPUs.
- The Live ISO autologins directly into Hyprland (user: hornero-live) with idle lock and screen blanking disabled.
- For QEMU without VirGL/3D acceleration, please select the built-in "HorneroOS installer (Safe Graphics)" boot menu entry (passes copytoram=n nomodeset WLR_RENDERER=pixman), OR use the preinstalled QCOW2 image above, which includes an automatic systemd user-environment generator (hornero-vm-gpu-detect) that enables llvmpipe + Qt software rendering whenever no 3D render node is present.

Happy to provide any adjustments or test builds if needed. Thanks for building DistroSea!

Best regards,
Ulises Jeremías Cornejo Fandos
HorneroOS Maintainer — https://www.horneroos.com/
```

---

## Honest Caveats (Disclosed Upfront)

1. **No Audio:** DistroSea streams via HTML5 `noVNC`, so PipeWire audio cannot be heard.
2. **No 3D Acceleration:** Without VirGL (`virtio-vga-gl`), Hyprland animations and Quickshell blurs run on CPU rasterization (`pixman` / `llvmpipe`) at reduced frame rate.
3. **Full-Fidelity Local Path:** Direct visitors who want 60 FPS + audio to `https://www.horneroos.com/try/` (`quickget horneroos` or the signed `2.0 GB` Desktop QCOW2).
