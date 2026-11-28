terraform {
  required_version = ">= 1.6.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }
}

resource "google_compute_network" "playground" {
  name                    = "${var.project_name}-vpc"
  auto_create_subnetworks = false
}

resource "google_compute_subnetwork" "playground" {
  name          = "${var.project_name}-subnet"
  ip_cidr_range = "10.42.0.0/24"
  region        = var.region
  network       = google_compute_network.playground.id
}

resource "google_compute_firewall" "deny_imds_and_rfc1918_egress" {
  name      = "${var.project_name}-deny-internal-egress"
  network   = google_compute_network.playground.name
  direction = "EGRESS"
  priority  = 900

  deny {
    protocol = "all"
  }

  destination_ranges = [
    "169.254.0.0/16",
    "100.64.0.0/10",
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
  ]
}

resource "google_compute_firewall" "deny_smtp_egress" {
  name      = "${var.project_name}-deny-smtp-egress"
  network   = google_compute_network.playground.name
  direction = "EGRESS"
  priority  = 910

  deny {
    protocol = "tcp"
    ports    = ["25", "465", "587"]
  }

  destination_ranges = ["0.0.0.0/0"]
}

resource "google_compute_firewall" "allow_admin_ssh" {
  count     = length(var.admin_cidrs) > 0 ? 1 : 0
  name      = "${var.project_name}-allow-admin-ssh"
  network   = google_compute_network.playground.name
  direction = "INGRESS"
  priority  = 1000

  allow {
    protocol = "tcp"
    ports    = ["22"]
  }

  source_ranges = var.admin_cidrs
  target_tags   = ["hornero-playground-kvm"]
}

resource "google_compute_firewall" "allow_turn_webrtc" {
  name      = "${var.project_name}-allow-turn"
  network   = google_compute_network.playground.name
  direction = "INGRESS"
  priority  = 1010

  allow {
    protocol = "udp"
    ports    = ["3478"]
  }

  allow {
    protocol = "tcp"
    ports    = ["3478"]
  }

  source_ranges = ["0.0.0.0/0"]
  target_tags   = ["hornero-playground-kvm"]
}

resource "google_compute_instance" "nested_kvm_worker" {
  name         = "${var.project_name}-worker"
  machine_type = var.machine_type
  zone         = var.zone
  tags         = ["hornero-playground-kvm"]

  advanced_machine_features {
    enable_nested_virtualization = true
  }

  boot_disk {
    initialize_params {
      image = "debian-cloud/debian-12"
      size  = var.boot_disk_gb
      type  = "pd-ssd"
    }
  }

  network_interface {
    subnetwork = google_compute_subnetwork.playground.id
    access_config {}
  }

  scheduling {
    preemptible                 = var.use_spot
    automatic_restart           = var.use_spot ? false : true
    provisioning_model          = var.use_spot ? "SPOT" : "STANDARD"
    instance_termination_action = var.use_spot ? "STOP" : null
  }

  shielded_instance_config {
    enable_secure_boot = true
  }

  metadata = {
    enable-oslogin         = "TRUE"
    block-project-ssh-keys = "TRUE"
    serial-port-enable     = "FALSE"
    hornero-slots          = tostring(var.max_concurrent_sessions)
  }

  metadata_startup_script = <<-EOT
    #!/usr/bin/env bash
    set -euo pipefail
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq
    apt-get install -y -qq nftables
    mkdir -p /etc/nftables.d
    cat <<'EOF' > /etc/nftables.d/hornero-playground.nft
    table inet hornero_egress_guard {
      chain output {
        type filter hook output priority 0; policy accept;
        oifname "lo" accept
        oifname "docker0" accept
        oifname "br-*" accept
        meta l4proto ipv6-icmp accept
        # Prevent non-root QEMU/container processes from reaching GCE IMDS (169.254.169.254)
        meta skuid != 0 ip daddr 169.254.0.0/16 drop
        ip daddr 100.64.0.0/10 drop
        ip daddr 10.0.0.0/8 drop
        ip daddr 172.16.0.0/12 drop
        ip daddr 192.168.0.0/16 drop
        ip6 daddr fe80::/10 drop
        ip6 daddr fc00::/7 drop
        tcp dport { 25, 465, 587 } drop
      }

      chain forward {
        type filter hook forward priority 0; policy accept;
        ct state established,related accept
        iifname "docker0" oifname "docker0" accept
        iifname "br-*" oifname "br-*" accept
        meta l4proto ipv6-icmp accept
        # Block all bridged/routed QEMU/container traffic to GCE IMDS (169.254.169.254), RFC1918, CGNAT, IPv6 link-local/ULA, and SMTP
        ip daddr 169.254.0.0/16 drop
        ip daddr 100.64.0.0/10 drop
        ip daddr 10.0.0.0/8 drop
        ip daddr 172.16.0.0/12 drop
        ip daddr 192.168.0.0/16 drop
        ip6 daddr fe80::/10 drop
        ip6 daddr fc00::/7 drop
        tcp dport { 25, 465, 587 } drop
      }
    }
    EOF
    cat <<'EOF' > /etc/nftables.conf
    #!/usr/sbin/nft -f
    flush ruleset
    include "/etc/nftables.d/*.nft"
    EOF
    nft -c -f /etc/nftables.conf
    systemctl enable --now nftables
    systemctl restart nftables
  EOT
}
