# AWS account audit trail

This Terraform root owns the account's multi-Region CloudTrail management-event trail and its log bucket. It has separate state from the application infrastructure. The trail includes global-service events and writes signed digests to a private, encrypted, versioned S3 bucket.

Before applying, use an operator session with MFA. Run `aws sts get-caller-identity` and
`aws cloudtrail describe-trails` to confirm the account and check for an existing
multi-Region trail. Select the trail's permanent home Region. The local state lives outside
the repository next to alpha's state. Run `terraform init -backend-config="path=$HOME/.local/state/fermplot-account-audit/terraform.tfstate"`
in this directory.

Review a saved Terraform plan for the separate audit root. The plan should create the trail and log bucket resources only.

After an approved apply, verify `IsLogging` with `aws cloudtrail get-trail-status --name fermplot-account-audit --region <home-region>`. Confirm recent management log and digest delivery in the bucket, then use [CloudTrail log validation](https://docs.aws.amazon.com/awscloudtrail/latest/userguide/cloudtrail-log-file-validation-cli.html) to validate a delivered interval.

Budget for S3 log retention and use a separate read-only role for regular log review. The trail records all management events and one set of S3 data events. It records writes
under `alpha/` in the backup bucket so that you can check each nightly upload's TLS details (#286). That is one upload a night, plus the parts of a multipart upload. Add any other data-event selector with an explicit bucket and a cost review.
