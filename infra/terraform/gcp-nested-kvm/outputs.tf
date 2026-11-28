output "instance_name" {
  description = "GCP nested KVM worker instance name."
  value       = google_compute_instance.nested_kvm_worker.name
}

output "provisioning_model" {
  description = "Whether the worker uses SPOT or STANDARD scheduling."
  value       = var.use_spot ? "SPOT" : "STANDARD"
}

output "nested_virtualization_enabled" {
  description = "Confirms L1->L2 nested KVM flag is enabled."
  value       = google_compute_instance.nested_kvm_worker.advanced_machine_features[0].enable_nested_virtualization
}

output "cost_warning" {
  description = "Explicit cost comparison reminder against Hetzner bare-metal primary nodes."
  value       = "GCP n2-standard-16 on-demand is ~$567/mo (~$47-$71/slot) with L1->L2 nested KVM tax; prefer Hetzner AX42/EX44 (~EUR 46-59/mo) for baseline capacity and use GCP Spot strictly for burst."
}
