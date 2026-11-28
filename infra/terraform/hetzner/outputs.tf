output "server_model" {
  description = "Selected Hetzner dedicated server tier."
  value       = var.server_model
}

output "r2_bucket_name" {
  description = "Cloudflare R2 bucket holding HorneroOS QCOW2 base images."
  value       = cloudflare_r2_bucket.qcow2_artifacts.name
}

output "tunnel_cname_target" {
  description = "Cloudflare Tunnel CNAME target."
  value       = cloudflare_zero_trust_tunnel_cloudflared.playground.cname
}

output "turnstile_sitekey" {
  description = "Public Cloudflare Turnstile sitekey for the web launcher."
  value       = cloudflare_turnstile_widget.playground.id
}

output "cloud_init_sha256" {
  description = "SHA-256 digest of the rendered cloud-init provisioning script."
  value       = sha256(local.cloud_init_rendered)
}
