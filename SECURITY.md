# Security Policy

## Threat Model Overview

HorneroOS Playground executes untrusted browser visitors inside ephemeral QEMU/KVM virtual machines and ships host-side VM launcher scripts. Key invariants we enforce:

1. **VM Isolation & Ephemeral Storage:** Every browser session boots from a read-only base QCOW2 image via an isolated CoW overlay (`qemu-img create -b`) that is deleted upon termination or TTL expiration (`900s` default, `300s` idle timeout).
2. **Resource & Blast-Radius Bounds:**
   - Guest processes run inside `systemd-run --user --scope` with hard `MemoryMax` and `MemorySwapMax=0`.
   - Guest networking defaults to QEMU user-mode networking with `restrict=on` (`egress_mode="restrict"`).
   - Host firewall rules in Terraform drop outbound traffic to RFC1918 private networks, link-local IMDS (`169.254.169.254/32`), and SMTP ports (`25`, `465`, `587`).
3. **API & Authentication Controls:**
   - Per-session bearer tokens are generated with `secrets.token_urlsafe(32)` and compared in constant time (`hmac.compare_digest`).
   - Session creation enforces concurrency caps (`max_sessions`), per-IP sliding-window rate limits, strict edition allowlists (`desktop`, `studio`, `gaming`), and optional Cloudflare Turnstile verification.
   - All subprocess arguments are passed as argv arrays (`shell=False`), never interpolated through a shell.
4. **Symlink & Path-Traversal Safety:**
   - Guest overlay tooling (`demo/apply-demo-overlay.sh`) resolves and rejects symlinked directories/files before writing inside `--target-root`.
   - Static file serving in the orchestrator resolves canonical paths and rejects traversal outside `browser/web-client/`.
5. **Artifact Verification:** Official ISOs and QCOW2 images must be verified against SHA-256 checksums (`--verify-sha256`) and maintainer GPG signatures before launching.

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities, hypervisor escapes, SSRF/IMDS bypasses, or orchestrator authentication flaws.

Report vulnerabilities privately via GitHub Security Advisories on `HorneroOS/playground`:

- Navigate to **Security -> Advisories -> Report a vulnerability** in the `HorneroOS/playground` repository.
- Include reproduction steps, affected component (`orchestrator`, `launchers`, `demo`, or `infra`), and impact assessment.

We aim to acknowledge reports within 48 hours and provide a remediation timeline once reproduced.
