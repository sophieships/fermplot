resource "google_monitoring_notification_channel" "ops" {
  display_name = "fermPlot demo operator"
  type         = "email"
  labels       = { email_address = var.alert_email }
  depends_on   = [google_project_service.api]
}

locals {
  host_filter = "resource.type=\"gce_instance\" AND resource.labels.instance_id=\"${google_compute_instance.demo.instance_id}\""
}

resource "google_monitoring_alert_policy" "errors" {
  display_name          = "fermPlot application or host check failed"
  combiner              = "OR"
  notification_channels = [google_monitoring_notification_channel.ops.name]
  conditions {
    display_name = "Application error, stuck work or low disk"
    condition_matched_log {
      filter = <<-FILTER
        ${local.host_filter}
        ((log_id("fermplot_check") AND jsonPayload.result:"FAILED") OR
         (log_id("fermplot_docker") AND
           jsonPayload.log =~ "^\\{\\\"level\\\":\\\"(ERROR|CRITICAL)\\\",\\\"logger\\\":\\\"(app\\.|uvicorn\\.error\\\")"))
      FILTER
    }
  }
  alert_strategy {
    notification_rate_limit { period = "900s" }
  }
}

resource "google_logging_metric" "heartbeat" {
  name   = "fermplot_host_check"
  filter = "${local.host_filter} AND log_id(\"fermplot_check\") AND jsonPayload.result:\"check passed\""
}

resource "google_monitoring_alert_policy" "missing" {
  display_name          = "fermPlot host checks missing"
  combiner              = "OR"
  notification_channels = [google_monitoring_notification_channel.ops.name]
  conditions {
    display_name = "One hour without a successful check"
    condition_absent {
      filter   = "metric.type=\"logging.googleapis.com/user/${google_logging_metric.heartbeat.name}\" AND resource.type=\"gce_instance\" AND resource.label.instance_id=\"${google_compute_instance.demo.instance_id}\""
      duration = "3600s"
      aggregations {
        alignment_period   = "900s"
        per_series_aligner = "ALIGN_SUM"
      }
    }
  }
}

resource "google_monitoring_uptime_check_config" "public" {
  count        = local.live ? 1 : 0
  display_name = "fermPlot public authentication boundary"
  timeout      = "10s"
  period       = "300s"
  monitored_resource {
    type = "uptime_url"
    labels = {
      project_id = var.project
      host       = "alpha.fermplot.com"
    }
  }
  http_check {
    path         = "/api/auth/me"
    port         = 443
    use_ssl      = true
    validate_ssl = true
    accepted_response_status_codes { status_value = 401 }
  }
  depends_on = [google_project_service.api]
}

resource "google_monitoring_alert_policy" "public" {
  count                 = local.live ? 1 : 0
  display_name          = "fermPlot public API unavailable"
  combiner              = "OR"
  notification_channels = [google_monitoring_notification_channel.ops.name]
  conditions {
    display_name = "At least two locations failed"
    condition_threshold {
      filter          = "metric.type=\"monitoring.googleapis.com/uptime_check/check_passed\" AND resource.type=\"uptime_url\" AND metric.label.check_id=\"${google_monitoring_uptime_check_config.public[0].uptime_check_id}\""
      duration        = "300s"
      comparison      = "COMPARISON_GT"
      threshold_value = 1
      aggregations {
        alignment_period     = "600s"
        per_series_aligner   = "ALIGN_NEXT_OLDER"
        cross_series_reducer = "REDUCE_COUNT_FALSE"
      }
    }
  }
}

resource "google_logging_metric" "request_failures" {
  name = "fermplot_slow_or_failed_requests"
  # The Docker log field contains the API's JSON access record, including INFO-level 5xx.
  filter = <<-FILTER
    ${local.host_filter} AND log_id("fermplot_docker")
    AND jsonPayload.log:"\"logger\":\"app.core.access_log\""
    AND (jsonPayload.log =~ "\"status\":5[0-9]{2}[,}]" OR
         jsonPayload.log =~ "\"duration_ms\":([5-9][0-9]{3}|[1-9][0-9]{4,})[.,}]")
  FILTER
}

resource "google_monitoring_alert_policy" "request_failures" {
  display_name          = "fermPlot repeated HTTP 5xx or slow requests"
  combiner              = "OR"
  notification_channels = [google_monitoring_notification_channel.ops.name]
  conditions {
    display_name = "Two or more 5xx or five-second requests in five minutes"
    condition_threshold {
      filter          = "metric.type=\"logging.googleapis.com/user/${google_logging_metric.request_failures.name}\" AND resource.type=\"gce_instance\" AND resource.label.instance_id=\"${google_compute_instance.demo.instance_id}\""
      duration        = "0s"
      comparison      = "COMPARISON_GT"
      threshold_value = 1
      aggregations {
        alignment_period   = "300s"
        per_series_aligner = "ALIGN_SUM"
      }
    }
  }
}

variable "cleanup_alert_epoch" {
  description = "Unix timestamp for the operator to begin rehearsal cleanup, at least two hours before removal is due."
  type        = number
  default     = null
}

resource "google_monitoring_alert_policy" "cleanup" {
  count                 = local.disposable ? 1 : 0
  display_name          = "fermPlot rehearsal cleanup due"
  combiner              = "OR"
  notification_channels = [google_monitoring_notification_channel.ops.name]
  conditions {
    display_name = "Remove the disposable rehearsal resources"
    condition_prometheus_query_language {
      query               = "vector(time()) > ${coalesce(var.cleanup_alert_epoch, 0)}"
      duration            = "0s"
      evaluation_interval = "60s"
    }
  }
  lifecycle {
    precondition {
      condition     = var.cleanup_alert_epoch != null
      error_message = "Set cleanup_alert_epoch before provisioning a rehearsal."
    }
  }
}
