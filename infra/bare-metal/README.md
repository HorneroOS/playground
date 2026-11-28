# Bare-Metal KVM Deployment (Provider-Independent)

Deploy **HorneroOS Playground** onto any `x86_64` Linux machine with hardware KVM (`/dev/kvm`), QEMU/OVMF, `nftables`, and `systemd`.

- **Zero cloud vendor lock-in:** Runs identically on a home lab server, Hetzner, OVH, Netcup, Equinix, or on-prem rack.
- **Zero Kubernetes / Redis / PostgreSQL:** Pure Python 3.12+ stdlib orchestrator, in-memory bounded state + filesystem overlays, and systemd timers.

## Host Prerequisites

- Linux `x86_64` with `/dev/kvm` enabled
- `python3` (>= 3.12)
- `qemu-system-x86_64`, `qemu-utils` (`qemu-img`), `ovmf`
- `mesa-utils` / VirGL (`egl-headless` support)
- `nftables`, `caddy`, `logrotate`

## Files in This Directory

| File | Purpose |
|---|---|
| `deploy-bare-metal.sh` | Idempotent host bootstrapper (`--dry-run` supported) |
| `hornero-playground-orchestrator.service` | Hardened systemd service running the Python orchestrator |
| `hornero-playground-reaper.service` | Oneshot orphan directory & scope reaper |
| `hornero-playground-reaper.timer` | Runs the safety reaper every 5 minutes |
| `Caddyfile` | TLS reverse proxy blocking external `/metrics` and routing WebRTC/noVNC |
| `nftables-egress.nft` | Host egress firewall blocking IMDS, CGNAT, RFC1918, IPv6 ULA/LL, SMTP |
| `logrotate-hornero-playground` | Daily log rotation (14-day retention) |

## Quickstart

```bash
# 1. Preview all deployment steps without modifying the host
./infra/bare-metal/deploy-bare-metal.sh --dry-run

# 2. Deploy on the target KVM host (after placing verified horneroos.qcow2)
sudo ./infra/bare-metal/deploy-bare-metal.sh --base-image /var/lib/hornero/horneroos.qcow2

# 3. Configure admin & presenter secrets in /etc/hornero-playground/orchestrator.env
#    HORNERO_PG_ADMIN_TOKEN=<random-secret>
#    HORNERO_PG_PRESENTER_TOKEN=<separate-random-secret>
```
