variable "project_name" {
  description = "Resource name prefix for GCP nested KVM burst nodes."
  type        = string
  default     = "horneroos-playground"
}

variable "region" {
  description = "GCP region."
  type        = string
  default     = "us-central1"
}

variable "zone" {
  description = "GCP zone supporting N2 nested virtualization."
  type        = string
  default     = "us-central1-a"
}

variable "machine_type" {
  description = "GCP machine type with nested KVM support (recommended n2-standard-16: 16 vCPU, 64 GiB)."
  type        = string
  default     = "n2-standard-16"
}

variable "use_spot" {
  description = "Use Spot VM pricing (~$0.08-$0.31/hr vs ~$567/mo on-demand) for burst capacity."
  type        = bool
  default     = true
}

variable "boot_disk_gb" {
  description = "Root SSD size in GiB for base QCOW2 and ephemeral CoW overlays."
  type        = number
  default     = 120
}

variable "max_concurrent_sessions" {
  description = "Maximum concurrent HorneroOS KVM slots on this burst node."
  type        = number
  default     = 8

  validation {
    condition     = var.max_concurrent_sessions >= 1 && var.max_concurrent_sessions <= 12
    error_message = "max_concurrent_sessions must be between 1 and 12 on n2-standard-16."
  }
}

variable "admin_cidrs" {
  description = "Operator CIDR blocks permitted to SSH."
  type        = list(string)
  default     = []

  validation {
    condition     = !contains(var.admin_cidrs, "0.0.0.0/0") && !contains(var.admin_cidrs, "::/0")
    error_message = "admin_cidrs must not include 0.0.0.0/0 or ::/0."
  }
}
