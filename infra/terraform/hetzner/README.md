# Hetzner Bare-Metal KVM + Cloudflare Edge (Primary Deployment)

This module provisions the recommended primary infrastructure for **HorneroOS Playground**:

- **Compute (Hetzner Dedicated Robot `AX42` or `EX44`):**
  - `AX42` (AMD Ryzen 7 PRO 8700GE, 8c/16t + Radeon iGPU, 64 GiB DDR5 ECC, 2x512 GB NVMe): **~EUR 46–99/mo** — host Radeon iGPU backs QEMU `virtio-vga-gl` (VirGL) directly without nested KVM tax (**4–6 conservative VirGL slots** unbenchmarked; **0 production-validated**).
  - `EX44` (Intel Core i5-13500, 14c/20t, 64 GiB DDR4, 2x512 GB NVMe): **EUR 59/mo** — **~6 conservative VirGL slots** or **~2–4 smooth `llvmpipe` slots** if CPU-only (unbenchmarked; **0 production-validated**).
- **Artifact Storage (`cloudflare_r2_bucket`):** Stores signed HorneroOS QCOW2 base images (>2 GB GitHub Release asset cap) with zero R2 egress fees.
- **Ingress & Bot Defense (`cloudflare_zero_trust_tunnel_cloudflared` + `cloudflare_turnstile_widget`):** Terminates HTTPS cleanly without exposing orchestrator port `8080` directly to the public internet.
- **Security Controls (`cloud-init.yaml.tftpl` + `hcloud_firewall`):**
  - Drops outbound RFC1918 (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`), link-local IMDS (`169.254.169.254`), and SMTP (`25`, `465`, `587`).
  - Caps concurrent slots (`max_concurrent_sessions <= 14`) and enforces `HORNERO_PG_EGRESS_MODE=restrict`.

## Usage

```bash
cd infra/terraform/hetzner
terraform init
terraform plan \
  -var="cloudflare_account_id=$CF_ACCOUNT_ID" \
  -var="cloudflare_zone_id=$CF_ZONE_ID" \
  -var='admin_cidrs=["203.0.113.10/32"]'
```

Apply `cloud-init.yaml.tftpl` on your Hetzner Robot `AX42`/`EX44` installimage pass (or Hetzner Cloud control-plane nodes) and supply `HORNERO_TURN_SHARED_SECRET` and `HORNERO_TURNSTILE_SECRET` via host environment secrets outside Terraform state.
