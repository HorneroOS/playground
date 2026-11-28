# OSU Open Source Lab (OSUOSL) — Hosting Request Draft

> **Status:** Draft prepared for maintainer review. **Do NOT submit externally without explicit maintainer approval.**
> **Program URL:** <https://osuosl.org/services/hosting/>
> **Last verified:** 2026-11-28

## Project Overview

- **Project Name:** HorneroOS
- **Website:** <https://www.horneroos.com/>
- **Source Repositories:** <https://github.com/HorneroOS> (core composition `hornero`, Quickshell desktop `shell`, declarative defaults `config`, Calamares/Archiso `installer`, VM acceptance suite `qa`, unified demo & VM platform `playground`, documentation `docs`, extensions `plugins`).
- **License:** OSI-approved open-source licenses across all repositories.

## Hosting Request

HorneroOS requests community open-source hosting support from OSUOSL for two high-leverage needs:

1. **Official Artifact Mirroring & Release Distribution:** Hosting signed Archiso Live ISOs (e.g., `v0.2.0` at `6.55 GiB` / `7.0 GB`) and official preinstalled QCOW2 virtual machine images (`horneroos-0.2.0-desktop-qemu-x86_64.qcow2.zst` at `1.88 GiB` / `2.0 GB` + `.sha256` + `.sig`), avoiding GitHub Releases' 2 GiB per-asset limit.
2. **KVM Build / Acceptance Runner (or Small Pilot Node):** An `x86_64` KVM-capable VM or bare-metal slice (16–32 GiB RAM, 8+ vCPUs, 200+ GiB SSD) to run automated `HorneroOS/installer` QCOW2/ISO builds and `HorneroOS/qa` graphical acceptance suites on release candidates without relying on a maintainer's personal laptop.

## Operational Readiness & Security Posture

- Provider-independent bare-metal deployment manifests are already implemented and tested in `HorneroOS/playground/infra/bare-metal/` (`systemd` units, Caddy TLS, `nftables` egress isolation, logrotate, automated 5-minute orphan reaper).
- All guest VMs run unprivileged with strict `systemd-run` memory/CPU caps (`MemoryMax`, `MemorySwapMax=0`, `CPUQuota`), disposable CoW overlays, and zero persistent visitor credentials.
- No outbound SMTP, no unrestricted egress, and full audit logging without recording sensitive session content.

## Requested Maintainer Fields Before Submission

- [ ] Primary & secondary maintainer names, emails, and SSH public keys
- [ ] Project community traction summary (GitHub stars, AUR downloads, release cadence)
- [ ] Preferred mirror domain / DNS CNAME (`mirror.horneroos.com` or `downloads.horneroos.com`)
