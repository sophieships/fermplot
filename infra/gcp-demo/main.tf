variable "project" { type = string }
variable "billing_account" { type = string }
variable "aws_account" { type = string }
variable "alert_email" { type = string }
variable "phase" {
  type = string
  validation {
    condition     = contains(["rehearsal", "candidate", "live"], var.phase)
    error_message = "Choose rehearsal, candidate or live explicitly."
  }
}

locals {
  disposable      = var.phase == "rehearsal"
  live            = var.phase == "live"
  deletion_policy = local.disposable ? "DELETE" : "PREVENT"
  backup_prefix   = local.live ? "alpha" : "gce-check"
}

variable "operator_cidr" {
  type = string
  validation {
    condition     = can(cidrnetmask(var.operator_cidr)) && endswith(var.operator_cidr, "/32")
    error_message = "SSH requires one operator IPv4 address with /32."
  }
}
variable "ssh_public_key" {
  type = string
  validation {
    condition     = can(regex("^ssh-ed25519 [A-Za-z0-9+/=]+( [^\\r\\n]*)?$", trimspace(var.ssh_public_key)))
    error_message = "Supply one Ed25519 public key."
  }
}

data "google_project" "demo" {
  project_id = var.project
  depends_on = [google_project_service.api]
}

resource "google_project_service" "api" {
  for_each = toset([
    "cloudresourcemanager.googleapis.com", "cloudbilling.googleapis.com",
    "compute.googleapis.com", "iam.googleapis.com", "billingbudgets.googleapis.com",
    "logging.googleapis.com", "monitoring.googleapis.com"
  ])
  service            = each.key
  disable_on_destroy = false
}

resource "google_billing_budget" "demo" {
  provider        = google.budget
  billing_account = var.billing_account
  display_name    = "fermPlot demo before credits"
  budget_filter {
    projects               = ["projects/${data.google_project.demo.number}"]
    credit_types_treatment = "EXCLUDE_ALL_CREDITS"
    calendar_period        = "MONTH"
  }
  amount {
    specified_amount {
      currency_code = "USD"
      units         = "40"
    }
  }
  dynamic "threshold_rules" {
    for_each = [0.5, 0.8, 1.0]
    content {
      threshold_percent = threshold_rules.value
    }
  }
  all_updates_rule {
    monitoring_notification_channels = [google_monitoring_notification_channel.ops.id]
  }
  lifecycle {
    precondition {
      condition     = data.google_project.demo.billing_account == var.billing_account
      error_message = "The project must use the approved billing account."
    }
  }
  depends_on = [google_project_service.api]
}

resource "google_service_account" "host" {
  account_id   = "fermplot-demo"
  display_name = "fermPlot demo host"
  depends_on   = [google_billing_budget.demo]
}

resource "google_project_iam_member" "telemetry" {
  for_each = toset(["roles/logging.logWriter", "roles/monitoring.metricWriter"])
  project  = var.project
  role     = each.key
  member   = google_service_account.host.member
}

resource "google_compute_network" "demo" {
  name                    = "fermplot-demo"
  auto_create_subnetworks = false
  depends_on              = [google_billing_budget.demo]
}

resource "google_compute_subnetwork" "demo" {
  name          = "fermplot-demo"
  network       = google_compute_network.demo.id
  ip_cidr_range = "10.87.0.0/28"
}

data "http" "edge" {
  count = local.live ? 1 : 0
  url   = "https://api.cloudflare.com/client/v4/ips"
  lifecycle {
    postcondition {
      condition     = self.status_code == 200 && jsondecode(self.response_body).success && length(jsondecode(self.response_body).result.ipv4_cidrs) > 0
      error_message = "Cloudflare must supply the current IPv4 proxy ranges."
    }
  }
}

resource "google_compute_firewall" "ingress" {
  for_each = merge({ "22" = [var.operator_cidr] }, local.live ? {
    "443" = jsondecode(data.http.edge[0].response_body).result.ipv4_cidrs
  } : {})
  name                    = "fermplot-demo-${each.key}"
  network                 = google_compute_network.demo.id
  source_ranges           = each.value
  target_service_accounts = [google_service_account.host.email]
  allow {
    protocol = "tcp"
    ports    = [each.key]
  }
}

resource "google_compute_address" "origin" {
  name            = "fermplot-demo"
  network_tier    = "STANDARD"
  depends_on      = [google_billing_budget.demo]
  deletion_policy = local.deletion_policy
}

resource "google_compute_disk" "data" {
  name            = "fermplot-data"
  type            = "pd-balanced"
  size            = 40
  depends_on      = [google_billing_budget.demo]
  deletion_policy = local.deletion_policy
}

resource "google_compute_instance" "demo" {
  name                = "fermplot-demo"
  machine_type        = "e2-medium"
  deletion_protection = !local.disposable
  deletion_policy     = local.deletion_policy
  dynamic "scheduling" {
    for_each = local.disposable && var.cleanup_alert_epoch != null ? [var.cleanup_alert_epoch] : []
    content {
      instance_termination_action = "DELETE"
      termination_time            = timeadd("1970-01-01T00:00:00Z", "${scheduling.value + 3600}s")
    }
  }
  boot_disk {
    initialize_params {
      image = "ubuntu-os-cloud/ubuntu-2404-lts-amd64"
      size  = 25
      type  = "pd-balanced"
    }
  }
  attached_disk {
    source      = google_compute_disk.data.id
    device_name = google_compute_disk.data.name
  }
  network_interface {
    subnetwork = google_compute_subnetwork.demo.id
    access_config {
      nat_ip       = google_compute_address.origin.address
      network_tier = google_compute_address.origin.network_tier
    }
  }
  service_account {
    email  = google_service_account.host.email
    scopes = ["cloud-platform"]
  }
  shielded_instance_config {
    enable_secure_boot = true
  }
  metadata = {
    block-project-ssh-keys = "TRUE"
    ssh-keys               = "fermdeploy:${trimspace(var.ssh_public_key)}"
    backup-role            = local.disposable ? "" : aws_iam_role.bridge["backup"].arn
    backup-prefix          = local.backup_prefix
    phase                  = var.phase
    bootstrap              = file("${path.module}/bootstrap.sh")
    check                  = file("${path.module}/check.sh")
    vhost                  = file("${path.module}/../../docker/nginx/app-vhost.example.conf")
    maintenance            = file("${path.module}/../../docker/nginx/maintenance.html")
  }
  depends_on = [google_project_iam_member.telemetry, aws_iam_role_policy.bridge]
  lifecycle {
    ignore_changes = [boot_disk[0].initialize_params[0].image]
  }
}

output "origin_ipv4" {
  value = google_compute_address.origin.address
}
output "mail_role" {
  value = local.disposable ? null : aws_iam_role.bridge["mail"].arn
}
