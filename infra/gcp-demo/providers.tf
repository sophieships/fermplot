terraform {
  required_version = ">= 1.5"
  backend "local" {}
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 7.0"
    }
    http = {
      source  = "hashicorp/http"
      version = "~> 3.0"
    }
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

provider "google" {
  project = var.project
  region  = "us-west1"
  zone    = "us-west1-b"
}

provider "aws" {
  region              = "us-east-1"
  allowed_account_ids = [var.aws_account]
}

provider "google" {
  alias                 = "budget"
  project               = var.project
  billing_project       = var.project
  user_project_override = true
}
