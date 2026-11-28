# DistroSea Submission Dossier — HorneroOS

> **Channel:** Submit via [distrosea.com/contact/](https://distrosea.com/contact/) (DistroSea does not use pull-request manifests).
> **Role in Playground Strategy:** Secondary zero-cost discovery listing. Link visitors to the WebRTC HorneroOS Playground and Quickemu/QCOW2 local VM downloads for 60 FPS audio-enabled evaluation.

---

## Distribution Metadata (Ready to Send)

- **Distribution Name:** HorneroOS
- **Website:** https://www.horneroos.com/
- **Source Organization:** https://github.com/HorneroOS
- **Base:** Arch Linux (`x86_64`)
- **Desktop / Compositor:** Hyprland (default on Live ISO) + Quickshell (`hornero-shell`) + SDDM (`hornero-greeter`)
- **Target Release:** `0.2.0`
- **Release Tag:** https://github.com/HorneroOS/hornero/releases/tag/v0.2.0
- **Direct ISO URL:**
  `https://apvhgc6x8t0o0dzm.public.blob.vercel-storage.com/iso/horneroos-2026.11-x86_64.iso`
- **ISO Size:** `6.55 GiB` (`7,028,080,640` bytes; `7.0 GB` offline-capable ISO)
- **SHA-256 Checksum:**
  `f2c6f8b5bf01efcdec9330cc8bb2a2851807bf9ccfd7612df7d599c7d4302f17`
- **Checksum File:**
  `https://apvhgc6x8t0o0dzm.public.blob.vercel-storage.com/iso/horneroos-2026.11-x86_64.iso.sha256`
- **GPG Signature (`.sig`):**
  `https://apvhgc6x8t0o0dzm.public.blob.vercel-storage.com/iso/horneroos-2026.11-x86_64.iso.sig`
- **Signing Key Fingerprint:** `FCFBEE43925AB5429362278AE59EAB44AA2498DC`

### Official Preinstalled Desktop QCOW2 (Direct QEMU/KVM Evaluators)

- **Direct QCOW2 URL (`.zst`):**
  `https://apvhgc6x8t0o0dzm.public.blob.vercel-storage.com/vm/horneroos-0.2.0-desktop-qemu-x86_64.qcow2.zst`
- **Compressed Size:** `1.88 GiB` (`2,018,034,044` bytes; `2.0 GB`)
- **SHA-256 Checksum:**
  `3d548aa017e1ff7acb04144ce244f0d9009f172667aa8304652046281bf458fc`

---

## Boot & Graphics Notes for DistroSea Operators

- **Boot Firmware:** Supports both UEFI (`systemd-boot`) and BIOS (`syslinux`).
- **Live User Autologin:** Boots directly into `hornero-live` (`Session=hyprland.desktop`) via SDDM with idle sleep/lock inhibitors active.
- **Recommended Safe-Graphics Boot Entry (No 3D GPU):**
  If QEMU runs without VirGL (`virtio-vga` / unaccelerated framebuffer), select the built-in **"HorneroOS (Safe Graphics)"** boot menu entry, which appends:
  ```text
  nomodeset WLR_RENDERER=pixman
  ```
- **Recommended Minimum VM Resources:** `4096 MiB` RAM (`4 GiB`), `2–4` vCPUs.

---

## Honest Caveats (Disclosed Upfront)

1. **No Audio:** DistroSea streams via HTML5 `noVNC`, so PipeWire audio cannot be heard.
2. **No 3D Acceleration:** Without VirGL (`virtio-vga-gl`), Hyprland animations and Quickshell blurs run on CPU rasterization (`pixman` / `llvmpipe`) at reduced frame rate.
3. **Artifact Updates:** `v0.2.0` is the current signed offline-capable ISO with Hornero Signal and verified UEFI + Legacy BIOS boot; refresh the submission URL whenever a newer signed ISO is published via `HorneroOS/installer`.
