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
- **Target Release:** `0.2.0-preview32`
- **Release Tag:** https://github.com/HorneroOS/hornero/releases/tag/v0.2.0-preview32
- **Direct ISO URL:**
  `https://apvhgc6x8t0o0dzm.public.blob.vercel-storage.com/iso/horneroos-2026.10-preview32-x86_64.iso`
- **ISO Size:** `2.7 GB` (`2,931,294,208` bytes)
- **SHA-256 Checksum:**
  `b8cd0f8604bc69f7d2112fb8bccd97115d32d197e9c92c62e02faf5de6345aec`
- **Checksum File:**
  `https://apvhgc6x8t0o0dzm.public.blob.vercel-storage.com/iso/horneroos-2026.10-preview32-x86_64.iso.sha256`
- **GPG Signature (`.sig`):**
  `https://apvhgc6x8t0o0dzm.public.blob.vercel-storage.com/iso/horneroos-2026.10-preview32-x86_64.iso.sig`
- **Signing Key Fingerprint:** `FCFBEE43925AB5429362278AE59EAB44AA2498DC`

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
3. **ISO Version Lag:** `v0.2.0-preview32` predates Hornero Signal updates; refresh the submission URL once the next signed ISO is published via `HorneroOS/installer`.
