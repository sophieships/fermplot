locals {
  bucket = "arn:aws:s3:::fermplot-backups-${var.aws_account}"
  ses    = "arn:aws:ses:us-east-1:${var.aws_account}"
  permissions = { for name, statements in {
    mail = [{
      Effect    = "Allow"
      Action    = "ses:SendEmail"
      Resource  = ["${local.ses}:identity/fermplot.com", "${local.ses}:configuration-set/fermplot-beta"]
      Condition = { StringEquals = { "ses:FromAddress" = "noreply@fermplot.com" } }
    }]
    backup = [
      {
        Effect   = "Allow"
        Action   = ["s3:ListBucket", "s3:GetBucketLocation"]
        Resource = local.bucket
      },
      {
        Effect   = "Allow"
        Action   = ["s3:PutObject", "s3:AbortMultipartUpload"]
        Resource = "${local.bucket}/${local.backup_prefix}/*"
      },
      {
        Effect    = "Allow"
        Action    = "cloudwatch:PutMetricData"
        Resource  = "*"
        Condition = { StringEquals = { "cloudwatch:namespace" = "fermplot/capacity" } }
      }
    ]
  } : name => statements if !local.disposable }
}

resource "aws_iam_role" "bridge" {
  for_each = local.permissions
  name     = "fermplot-gce-${each.key}"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Federated = "accounts.google.com" }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = { StringEquals = {
        "accounts.google.com:sub"  = google_service_account.host.unique_id
        "accounts.google.com:aud"  = google_service_account.host.unique_id
        "accounts.google.com:oaud" = "fermplot-gce-${each.key}"
      } }
    }]
  })
}

resource "aws_iam_role_policy" "bridge" {
  for_each = local.permissions
  name     = "fermplot-${each.key}"
  role     = aws_iam_role.bridge[each.key].name
  policy   = jsonencode({ Version = "2012-10-17", Statement = each.value })
}
