terraform {
  required_providers {
    aws = { source = "hashicorp/aws" }
  }
}

variable "account_id" {
  type = string
}

variable "region" {
  type = string
}

variable "email" {
  type = string
}

variable "name" {
  type = string
}

variable "description" {
  type = string
}

variable "namespace" {
  type = string
}

variable "metric_name" {
  type = string
}

variable "dimensions" {
  type = map(string)
}

resource "aws_sns_topic" "backup_alarm" {
  name = var.name
}

resource "aws_sns_topic_policy" "backup_alarm" {
  arn = aws_sns_topic.backup_alarm.arn

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect    = "Allow"
        Principal = { AWS = "arn:aws:iam::${var.account_id}:root" }
        Action    = "sns:*"
        Resource  = aws_sns_topic.backup_alarm.arn
      },
      {
        Effect    = "Allow"
        Principal = { Service = "cloudwatch.amazonaws.com" }
        Action    = "sns:Publish"
        Resource  = aws_sns_topic.backup_alarm.arn
        Condition = {
          ArnEquals = { "aws:SourceArn" = "arn:aws:cloudwatch:${var.region}:${var.account_id}:alarm:${var.name}" }
        }
      }
    ]
  })
}

resource "aws_sns_topic_subscription" "backup_alarm" {
  topic_arn = aws_sns_topic.backup_alarm.arn
  protocol  = "email"
  endpoint  = var.email
}

resource "aws_cloudwatch_metric_alarm" "backup_missed" {
  alarm_name          = var.name
  alarm_description   = var.description
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 26
  datapoints_to_alarm = 26
  metric_name         = var.metric_name
  namespace           = var.namespace
  period              = 3600
  statistic           = "Sum"
  threshold           = 1
  treat_missing_data  = "breaching"
  dimensions          = var.dimensions
  alarm_actions       = [aws_sns_topic.backup_alarm.arn]
  ok_actions          = [aws_sns_topic.backup_alarm.arn]

  depends_on = [aws_sns_topic_policy.backup_alarm]
}
