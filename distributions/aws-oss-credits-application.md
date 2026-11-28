# AWS Cloud Credits for Open Source — Ready-to-Send Application Draft

> **Status:** Draft prepared for maintainer review. **Do NOT submit externally without explicit maintainer approval.**
> **Program URL:** <https://aws.amazon.com/government-education/open-source/>
> **Last verified:** 2026-11-28

## Project Summary

- **Project Name:** HorneroOS
- **Website:** <https://www.horneroos.com/>
- **GitHub Organization:** <https://github.com/HorneroOS>
- **License:** OSI-approved open-source licenses across the HorneroOS ecosystem (`MIT` / `GPL-3.0` per repository; `HorneroOS/playground` is `MIT`).
- **Category:** Open-source Linux distribution, Wayland desktop shell (Quickshell / Qt 6), software discovery ecosystem, and reproducible workstation tooling.

## Intended Use of AWS Promotional Credits

HorneroOS is building **Hornero Playground** (`https://github.com/HorneroOS/playground`), an open-source, ephemeral virtual-workstation platform allowing anyone to test real HorneroOS releases in their browser or download verified preinstalled QCOW2 images without modifying their local machine.

Credits would be used strictly for:

1. **Object storage & global CDN distribution** (S3 + CloudFront) for signed official HorneroOS ISOs, preinstalled QCOW2 virtual machine appliances, `.sha256` checksums, and GPG `.sig` signatures.
2. **Release artifact verification & CI build capacity** for generating official Full HD (`1920x1080`) / 4K screenshots and running automated `HorneroOS/qa` smoke tests.
3. **Optional burst/pilot capacity** (noting that bare-metal KVM instances such as `c7i.metal-24xl` are cost-prohibitive for always-on free demos; AWS credits are best directed toward artifact distribution and burst testing rather than 24/7 `.metal` hosting).

## Security & Abuse Prevention Controls Already Implemented

- One isolated KVM VM per public session with read-only golden base images and disposable CoW overlays deleted on session end.
- Strict 12-state session lifecycle with configurable 20-minute maximum TTL, 5-minute idle timeout, per-IP rate limiting, Cloudflare Turnstile gating, and emergency global kill-switch (`POST /api/v1/admin/kill-switch`).
- Host-level `nftables` (`input`/`output`/`forward`) egress isolation blocking IMDS (`169.254.169.254` / `169.254.0.0/16`), RFC1918, IPv6 ULA/link-local, and SMTP (`25/465/587`).
- Full STRIDE threat model published at `HorneroOS/docs/architecture/hornero-playground-threat-model.md`.

## Requested Maintainer Fields Before Submission

- [ ] Maintainer legal name & contact email
- [ ] AWS Account ID (dedicated non-production org account with hard billing alarms)
- [ ] Requested annual credit amount (recommended initial ask: USD $1,000–$2,500 for artifact hosting, CDN egress, and burst QA verification)
