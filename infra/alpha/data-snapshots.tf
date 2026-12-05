variable "backup_alert_email" {
  description = "Set this address to enable daily data-volume snapshots and email alerts for missing snapshots or SQL backups."
  type        = string
  default     = null

  validation {
    condition     = var.backup_alert_email == null || can(regex("^[^@[:space:]]+@[^@[:space:]]+$", var.backup_alert_email))
    error_message = "Provide an email address or leave scheduled backup monitoring disabled with null."
  }
}

variable "backup_heartbeat_region" {
  description = "Region used by FERMPLOT_BACKUP_METRIC_REGION on the host."
  type        = string
  default     = "us-east-1"
}

provider "aws" {
  alias  = "backup_heartbeat"
  region = var.backup_heartbeat_region

  default_tags {
    tags = {
      Project = "fermplot"
      Stack   = "alpha"
    }
  }
}

locals {
  data_snapshots_enabled = var.backup_alert_email != null
  data_snapshot_arns     = "arn:aws:ec2:${var.region}::snapshot/*"
  data_snapshot_schedule = "fermplot-alpha-data-daily"
}

resource "aws_iam_role" "data_snapshots" {
  count = local.data_snapshots_enabled ? 1 : 0
  name  = "fermplot-alpha-data-snapshots"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "dlm.amazonaws.com" }
      Action    = "sts:AssumeRole"
      Condition = {
        StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id }
        ArnLike      = { "aws:SourceArn" = "arn:aws:dlm:${var.region}:${data.aws_caller_identity.current.account_id}:policy/*" }
      }
    }]
  })
}

resource "aws_iam_role_policy" "data_snapshots" {
  count = local.data_snapshots_enabled ? 1 : 0
  name  = "fermplot-alpha-data-snapshots"
  role  = aws_iam_role.data_snapshots[0].name

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["ec2:DescribeVolumes", "ec2:DescribeInstances", "ec2:DescribeSnapshots", "ec2:DescribeAvailabilityZones"]
        Resource = "*"
      },
      {
        Effect   = "Allow"
        Action   = "ec2:CreateSnapshot"
        Resource = aws_ebs_volume.data.arn
      },
      {
        Effect   = "Allow"
        Action   = ["ec2:CreateSnapshot", "ec2:CreateTags"]
        Resource = local.data_snapshot_arns
        Condition = {
          ArnEquals = { "ec2:ParentVolume" = aws_ebs_volume.data.arn }
        }
      },
      {
        Effect   = "Allow"
        Action   = "ec2:DeleteSnapshot"
        Resource = local.data_snapshot_arns
        Condition = {
          ArnEquals    = { "ec2:ParentVolume" = aws_ebs_volume.data.arn }
          StringEquals = { "aws:ResourceTag/aws:dlm:lifecycle-schedule-name" = local.data_snapshot_schedule }
        }
      },
      {
        Effect   = "Allow"
        Action   = ["events:PutRule", "events:DeleteRule", "events:DescribeRule", "events:EnableRule", "events:DisableRule", "events:ListTargetsByRule", "events:PutTargets", "events:RemoveTargets"]
        Resource = "arn:aws:events:${var.region}:${data.aws_caller_identity.current.account_id}:rule/AwsDataLifecycleRule.managed-cwe.*"
      }
    ]
  })
}

resource "aws_dlm_lifecycle_policy" "data_snapshots" {
  count              = local.data_snapshots_enabled ? 1 : 0
  description        = "Daily snapshots of the alpha data volume"
  execution_role_arn = aws_iam_role.data_snapshots[0].arn
  state              = "ENABLED"

  policy_details {
    resource_types = ["VOLUME"]
    target_tags    = { Name = aws_ebs_volume.data.tags["Name"] }

    schedule {
      name = local.data_snapshot_schedule

      create_rule {
        interval      = 24
        interval_unit = "HOURS"
        times         = ["10:00"]
      }

      retain_rule {
        count = 7
      }
    }
  }

  depends_on = [aws_iam_role_policy.data_snapshots, aws_volume_attachment.data]
}

module "data_snapshot_alarm" {
  count  = local.data_snapshots_enabled ? 1 : 0
  source = "../modules/backup-alarm"

  account_id  = data.aws_caller_identity.current.account_id
  region      = var.region
  email       = var.backup_alert_email
  name        = "fermplot-alpha-data-snapshot-missed"
  description = "No completed alpha data-volume snapshot in 26 hourly periods"
  namespace   = "AWS/EBS"
  metric_name = "SnapshotsCreateCompleted"
  dimensions  = { DLMPolicyId = aws_dlm_lifecycle_policy.data_snapshots[0].id }
}

module "sql_backup_alarm" {
  count     = local.data_snapshots_enabled ? 1 : 0
  source    = "../modules/backup-alarm"
  providers = { aws = aws.backup_heartbeat }

  account_id  = data.aws_caller_identity.current.account_id
  region      = var.backup_heartbeat_region
  email       = var.backup_alert_email
  name        = "fermplot-backup-missed"
  description = "No verified alpha SQL backup in 26 hourly periods"
  namespace   = "fermplot/capacity"
  metric_name = "backup_succeeded"
  dimensions  = { Prefix = "alpha" }
}

output "data_snapshot_policy_id" {
  value = one(aws_dlm_lifecycle_policy.data_snapshots[*].id)
}
