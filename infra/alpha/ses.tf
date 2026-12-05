provider "aws" {
  alias  = "ses"
  region = var.ses_region
}

resource "aws_sesv2_configuration_set" "app_mail" {
  provider               = aws.ses
  configuration_set_name = var.ses_configuration_set

  delivery_options {
    tls_policy = "REQUIRE"
  }

  lifecycle {
    prevent_destroy = true
  }
}
