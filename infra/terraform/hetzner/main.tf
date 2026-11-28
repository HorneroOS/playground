terraform {
  required_version = ">= 1.6.0"

  required_providers {
    hcloud = {
      source  = "hetznercloud/hcloud"
      version = "~> 1.49"
    }
    cloudflare = {
      source  = "cloudflare/cloudflare"
      version = "~> 4.45"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

locals {
  cloud_init_rendered = templatefile("${path.module}/cloud-init.yaml.tftpl", {
    max_concurrent_sessions = var.max_concurrent_sessions
    session_ttl_seconds     = var.session_ttl_seconds
    playground_hostname     = var.playground_hostname
    r2_bucket_name          = var.r2_bucket_name
    admin_cidrs             = var.admin_cidrs
    wireguard_cidrs         = var.wireguard_cidrs
  })
}

resource "random_id" "tunnel_secret" {
  byte_length = 32
}

resource "hcloud_firewall" "playground_edge" {
  name = "${var.project_name}-edge-fw"

  # Inbound SSH restricted strictly to operator CIDRs (never 0.0.0.0/0 by default).
  dynamic "rule" {
    for_each = var.admin_cidrs
    content {
      direction  = "in"
      protocol   = "tcp"
      port       = "22"
      source_ips = [rule.value]
    }
  }

  # WebRTC / TURN UDP+TCP media port
  rule {
    direction  = "in"
    protocol   = "udp"
    port       = "3478"
    source_ips = ["0.0.0.0/0", "::/0"]
  }

  rule {
    direction  = "in"
    protocol   = "tcp"
    port       = "3478"
    source_ips = ["0.0.0.0/0", "::/0"]
  }
}

resource "cloudflare_r2_bucket" "qcow2_artifacts" {
  account_id = var.cloudflare_account_id
  name       = var.r2_bucket_name
  location   = var.r2_location
}

resource "cloudflare_zero_trust_tunnel_cloudflared" "playground" {
  account_id = var.cloudflare_account_id
  name       = "${var.project_name}-tunnel"
  secret     = random_id.tunnel_secret.b64_std
}

resource "cloudflare_record" "playground_cname" {
  zone_id = var.cloudflare_zone_id
  name    = var.playground_subdomain
  content = cloudflare_zero_trust_tunnel_cloudflared.playground.cname
  type    = "CNAME"
  proxied = true
}

resource "cloudflare_turnstile_widget" "playground" {
  account_id = var.cloudflare_account_id
  name       = "${var.project_name}-turnstile"
  domains    = [var.playground_hostname]
  mode       = "managed"
}
