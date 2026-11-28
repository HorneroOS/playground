variable "project_name" {
  description = "Prefix applied to Hetzner and Cloudflare Playground resources."
  type        = string
  default     = "horneroos-playground"
}

variable "server_model" {
  description = "Target Hetzner dedicated server tier (AX42 has AMD Radeon iGPU for VirGL; EX44 is Intel 20-thread)."
  type        = string
  default     = "AX42"

  validation {
    condition     = contains(["AX42", "EX44", "AX52"], var.server_model)
    error_message = "server_model must be one of AX42, EX44, or AX52."
  }
}

variable "location" {
  description = "Hetzner datacenter location (e.g. fsn1, nbg1, hel1)."
  type        = string
  default     = "fsn1"
}

variable "max_concurrent_sessions" {
  description = "Hard cap on concurrent 4 GiB HorneroOS KVM slots per host."
  type        = number
  default     = 8

  validation {
    condition     = var.max_concurrent_sessions >= 1 && var.max_concurrent_sessions <= 14
    error_message = "max_concurrent_sessions must be between 1 and 14 for a 64 GiB node."
  }
}

variable "session_ttl_seconds" {
  description = "Maximum lifetime of an ephemeral browser VM session in seconds."
  type        = number
  default     = 900

  validation {
    condition     = var.session_ttl_seconds >= 60 && var.session_ttl_seconds <= 3600
    error_message = "session_ttl_seconds must be between 60 and 3600."
  }
}

variable "admin_cidrs" {
  description = "Operator CIDR blocks permitted to reach SSH port 22."
  type        = list(string)
  default     = []

  validation {
    condition     = !contains(var.admin_cidrs, "0.0.0.0/0") && !contains(var.admin_cidrs, "::/0")
    error_message = "admin_cidrs must not include 0.0.0.0/0 or ::/0."
  }
}

variable "wireguard_cidrs" {
  description = "Optional CIDR blocks permitted to reach WireGuard UDP port 51820."
  type        = list(string)
  default     = []

  validation {
    condition     = !contains(var.wireguard_cidrs, "0.0.0.0/0") && !contains(var.wireguard_cidrs, "::/0")
    error_message = "wireguard_cidrs must not include 0.0.0.0/0 or ::/0."
  }
}

variable "cloudflare_account_id" {
  description = "Cloudflare account ID owning R2, Tunnel, and Turnstile."
  type        = string
}

variable "cloudflare_zone_id" {
  description = "Cloudflare DNS zone ID for horneroos.com."
  type        = string
}

variable "playground_subdomain" {
  description = "Subdomain label for the Playground origin."
  type        = string
  default     = "playground"
}

variable "playground_hostname" {
  description = "Full public hostname for the Playground origin."
  type        = string
  default     = "playground.horneroos.com"
}

variable "r2_bucket_name" {
  description = "Cloudflare R2 bucket storing verified HorneroOS QCOW2 base images."
  type        = string
  default     = "horneroos-playground-images"
}

variable "r2_location" {
  description = "Cloudflare R2 geographic hint (WEUR, ENAM, etc.)."
  type        = string
  default     = "WEUR"
}
