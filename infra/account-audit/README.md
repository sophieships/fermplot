# AWS account audit trail

This Terraform root owns the account's multi-Region CloudTrail management-event trail and its log bucket. It has separate state from the application infrastructure. The trail includes global-service events and writes signed digests to a private, encrypted, versioned S3 bucket.

Before applying, use an MFA-backed operator session and run `aws sts get-caller-identity` and `aws cloudtrail describe-trails` to confirm the account and check for an existing multi-Region trail. Select the trail's permanent home Region. State is local and outside the repository, beside alpha's: run `terraform init -backend-config="path=$HOME/.local/state/fermplot-account-audit/terraform.tfstate"` in this directory. Review a saved Terraform plan for the separate audit root. The plan should create the trail and log bucket resources only.

After an approved apply, verify `IsLogging` with `aws cloudtrail get-trail-status --name fermplot-account-audit --region <home-region>`. Confirm recent management log and digest delivery in the bucket, then use [CloudTrail log validation](https://docs.aws.amazon.com/awscloudtrail/latest/userguide/cloudtrail-log-file-validation-cli.html) to validate a delivered interval.

Budget for S3 log retention and use a separate read-only role for regular log review. The trail covers management events by default. Choose any S3 data-event selectors separately, with an explicit bucket and cost review.
