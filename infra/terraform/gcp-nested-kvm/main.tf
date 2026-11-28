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
    "169.254.169.254/32",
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
    enable-oslogin = "TRUE"
    hornero-slots  = tostring(var.max_concurrent_sessions)
  }
}
