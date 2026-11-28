# GCP Nested KVM Burst Module (Alternative / Burst Only)

> **Cost Warning vs Hetzner Primary:**
> An `n2-standard-16` (16 vCPU, 64 GiB RAM) on GCP costs **~$567/month on-demand** (~$47–$71 per concurrent 4 GiB slot, excluding persistent disk and WebRTC video egress) and incurs L1->L2 nested virtualization overhead with no physical iGPU for VirGL.
>
> Use [infra/terraform/hetzner/](../hetzner/README.md) (**EUR 46–59/mo** bare-metal `AX42`/`EX44`) for baseline Playground capacity, and keep this module (`use_spot = true`, `~$0.08–$0.31/hr`) strictly for temporary event/launch bursts.

## Safeguards Included

- `enable_nested_virtualization = true` on `google_compute_instance`
- `SPOT` provisioning enabled by default (`use_spot = true`)
- Egress firewall dropping IMDS (`169.254.169.254/32`), RFC1918 ranges, and SMTP ports (`25`, `465`, `587`)
- Shielded VM Secure Boot enabled; SSH disabled unless `admin_cidrs` is explicitly supplied
