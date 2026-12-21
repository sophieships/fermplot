# alpha.fermplot.com host: the "Alpha host" table in docs/ops/deploy-production.md.
#
# Credentials come from the environment (AWS_* and CLOUDFLARE_API_TOKEN). State is
# local and outside the repository; it holds no secrets, but losing it orphans the
# resources below.

terraform {
  required_version = ">= 1.5"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
    cloudflare = {
      source  = "cloudflare/cloudflare"
      version = "~> 4.0"
    }
  }
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project = "fermplot"
      Stack   = "alpha"
    }
  }
}

provider "cloudflare" {}

variable "region" {
  description = "us-west-1 is nearest the users; beta and the backup bucket stay in us-east-1."
  type        = string
  default     = "us-west-1"
}

variable "instance_type" {
  type    = string
  default = "t4g.medium"
}

variable "operator_cidr" {
  description = "Address allowed to reach port 22."
  type        = string
}

variable "ssh_public_key" {
  description = "Public half of the operator key. Key pairs are regional, so beta's fermPlot pair is registered again here."
  type        = string
}

variable "availability_zone" {
  type    = string
  default = "us-west-1a"
}

variable "cloudflare_zone_id" {
  type    = string
  default = "aef768161108686c6373039f68586d4a"
}

variable "dns_cutover" {
  description = "Manage the proxied application record after the origin is healthy."
  type        = bool
  default     = false
}

variable "gcp_origin_ipv4" {
  description = "Set null explicitly for the original origin, or supply the approved static demo IPv4 address."
  type        = string

  validation {
    condition     = var.gcp_origin_ipv4 == null || can(cidrnetmask("${var.gcp_origin_ipv4}/32"))
    error_message = "Provide a single IPv4 address."
  }
}

variable "origin_tunnel_id" {
  description = "Cloudflare Tunnel ID to use instead of the direct origin. Set after testing the connector with a canary hostname."
  type        = string
  default     = null

  validation {
    condition     = var.origin_tunnel_id == null ? true : can(regex("^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", var.origin_tunnel_id))
    error_message = "The origin tunnel ID must be a Cloudflare Tunnel UUID."
  }
}

variable "allow_direct_origin_https" {
  description = "Keep the direct HTTPS ingress available during the tunnel cutover and while validating rollback."
  type        = bool
  default     = true
}

variable "ses_region" {
  description = "SES region with production access and the verified fermplot.com identity; alpha sends cross-region."
  default     = "us-east-1"
}

variable "ses_configuration_set" {
  default = "fermplot-beta"
}

locals {
  backup_bucket = "fermplot-backups-${data.aws_caller_identity.current.account_id}"
}

data "aws_subnet" "alpha" {
  availability_zone = var.availability_zone
  default_for_az    = true
}

resource "aws_key_pair" "alpha" {
  key_name   = "fermplot-alpha"
  public_key = var.ssh_public_key
}

data "aws_ssm_parameter" "ubuntu_2204_arm64" {
  name = "/aws/service/canonical/ubuntu/server/22.04/stable/current/arm64/hvm/ebs-gp2/ami-id"
}

data "cloudflare_ip_ranges" "cloudflare" {}

resource "aws_security_group" "alpha" {
  name        = "fermplot-alpha"
  description = "fermPlot alpha: ssh from the operator, https from Cloudflare"
  vpc_id      = data.aws_subnet.alpha.vpc_id

  ingress {
    description = "ssh from the operator"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = [var.operator_cidr]
  }

  dynamic "ingress" {
    for_each = var.allow_direct_origin_https ? [1] : []

    content {
      description      = "https from Cloudflare"
      from_port        = 443
      to_port          = 443
      protocol         = "tcp"
      cidr_blocks      = data.cloudflare_ip_ranges.cloudflare.ipv4_cidr_blocks
      ipv6_cidr_blocks = data.cloudflare_ip_ranges.cloudflare.ipv6_cidr_blocks
    }
  }

  lifecycle {
    precondition {
      condition     = var.allow_direct_origin_https || (var.dns_cutover && var.origin_tunnel_id != null)
      error_message = "Keep direct HTTPS ingress until the managed application record points to a verified tunnel."
    }
  }

  egress {
    from_port        = 0
    to_port          = 0
    protocol         = "-1"
    cidr_blocks      = ["0.0.0.0/0"]
    ipv6_cidr_blocks = ["::/0"]
  }
}

resource "aws_iam_role" "alpha" {
  name = "fermplot-alpha-backup"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

# Same shape as beta's fermplot-backups-write-only, with objects limited to alpha/.
resource "aws_iam_role_policy" "backups" {
  name = "fermplot-backups-write-only"
  role = aws_iam_role.alpha.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "ListBucket"
        Effect   = "Allow"
        Action   = ["s3:ListBucket", "s3:GetBucketLocation"]
        Resource = "arn:aws:s3:::${local.backup_bucket}"
      },
      {
        Sid      = "PutObjects"
        Effect   = "Allow"
        Action   = ["s3:PutObject", "s3:AbortMultipartUpload"]
        Resource = "arn:aws:s3:::${local.backup_bucket}/alpha/*"
      },
    ]
  })
}

data "aws_caller_identity" "current" {}

# Invites, password resets and access-request notices: EMAIL_BACKEND=ses in .env.prod.
resource "aws_iam_role_policy" "ses_send" {
  name = "fermplot-ses-send"
  role = aws_iam_role.alpha.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid    = "SendAsNoreply"
      Effect = "Allow"
      Action = ["ses:SendEmail"]
      Resource = [
        "arn:aws:ses:${var.ses_region}:${data.aws_caller_identity.current.account_id}:identity/fermplot.com",
        "arn:aws:ses:${var.ses_region}:${data.aws_caller_identity.current.account_id}:configuration-set/${var.ses_configuration_set}",
      ]
      Condition = { StringEquals = { "ses:FromAddress" = "noreply@fermplot.com" } }
    }]
  })
}

resource "aws_iam_instance_profile" "alpha" {
  name = "fermplot-alpha-backup"
  role = aws_iam_role.alpha.name
}

resource "aws_instance" "alpha" {
  ami                    = data.aws_ssm_parameter.ubuntu_2204_arm64.value
  instance_type          = var.instance_type
  subnet_id              = data.aws_subnet.alpha.id
  key_name               = aws_key_pair.alpha.key_name
  vpc_security_group_ids = [aws_security_group.alpha.id]
  iam_instance_profile   = aws_iam_instance_profile.alpha.name

  root_block_device {
    volume_type = "gp3"
    volume_size = 20
    encrypted   = true
  }

  metadata_options {
    http_tokens = "required"
    # The backend containers reach the instance role through the metadata service; the
    # frontend and worker networks are internal, with no default route (docker-compose.prod.yml).
    http_put_response_hop_limit = 2
  }

  tags = {
    Name = "fermplot-alpha"
  }

  lifecycle {
    # A newer AMI must not replace a host with data on it.
    ignore_changes = [ami]
  }
}

resource "aws_ebs_volume" "data" {
  availability_zone = data.aws_subnet.alpha.availability_zone
  type              = "gp3"
  size              = 40
  encrypted         = true

  tags = {
    Name = "fermplot-alpha-data"
  }
}

resource "aws_volume_attachment" "data" {
  device_name = "/dev/sdf"
  volume_id   = aws_ebs_volume.data.id
  instance_id = aws_instance.alpha.id
}

resource "aws_eip" "alpha" {
  domain = "vpc"

  tags = {
    Name = "fermplot-alpha"
  }
}

resource "aws_eip_association" "alpha" {
  allocation_id = aws_eip.alpha.id
  instance_id   = aws_instance.alpha.id
}

resource "cloudflare_record" "alpha" {
  count = var.dns_cutover ? 1 : 0

  zone_id = var.cloudflare_zone_id
  name    = "alpha"
  type    = var.origin_tunnel_id == null ? "A" : "CNAME"
  content = var.origin_tunnel_id == null ? coalesce(var.gcp_origin_ipv4, aws_eip.alpha.public_ip) : "${var.origin_tunnel_id}.cfargotunnel.com"
  proxied = true
  comment = var.origin_tunnel_id != null ? "fermPlot alpha Cloudflare Tunnel" : (var.gcp_origin_ipv4 == null ? "fermPlot alpha EC2 host" : "fermPlot alpha GCE host")

  lifecycle {
    prevent_destroy = true
    precondition {
      condition     = var.gcp_origin_ipv4 == null || var.origin_tunnel_id == null
      error_message = "Choose one origin for alpha."
    }
  }
}

output "instance_id" {
  value = aws_instance.alpha.id
}

output "public_ip" {
  value = aws_eip.alpha.public_ip
}

output "data_volume_id" {
  value = aws_ebs_volume.data.id
}
