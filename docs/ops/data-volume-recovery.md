# Data-volume snapshots and recovery

Alpha sends nightly and pre-migration PostgreSQL dumps to S3. The dumps exclude
uploads and retained inputs. See [Backups and restore](deploy-production.md#i-backups-and-restore).

The encrypted data volume holds PostgreSQL, uploads and retained inputs. One EBS
snapshot captures them together. Before admitting the first real user, enable daily
data-volume snapshots and keep a separately administered recovery copy ([#80](https://github.com/sophieships/fermplot/issues/80)).
Snapshots taken while the stack is running are crash-consistent and need PostgreSQL
recovery on startup. Keep taking the SQL dumps and the separate release snapshots
required before storage changes.

To activate daily snapshots and the two backup alarms, set `backup_alert_email` in
the existing private Terraform variables. If the cron job overrides
`FERMPLOT_BACKUP_METRIC_REGION`, set `backup_heartbeat_region` to match. The
configuration uses a local module, so rerun the `terraform init` from
[deploy-production.md](deploy-production.md#b-one-time-host-prep) before planning.
Before applying the plan, import an existing `fermplot-backup-missed` alarm if an
operator created it with the CLI. The apply moves its notifications to the new topic:

```bash
terraform import -var-file=$HOME/.local/state/fermplot-alpha-infra/terraform.tfvars \
  'module.sql_backup_alarm[0].aws_cloudwatch_metric_alarm.backup_missed' fermplot-backup-missed
```

Review the plan against the existing alpha state. The backup resources add the snapshot
policy, its role, and regional alarms and notification resources. A volume or attachment
replacement is a reason to stop. After the reviewed apply, confirm both SNS email
subscriptions.

Data Lifecycle Manager starts a snapshot in the hour after 10:00 UTC and retains
the seven latest scheduled copies. The CloudWatch alarm watches completed
snapshots for this policy and alerts on 26 hourly periods without a completion.
It can enter alarm before the first completed snapshot. Confirm that the first copy
uses encryption, matches the Terraform data volume, and returns the alarm to `OK`. After the
first week the list holds seven copies; a longer list means retention is not deleting.

```bash
policy_id=$(terraform -chdir=infra/alpha output -raw data_snapshot_policy_id)
data_volume_id=$(terraform -chdir=infra/alpha output -raw data_volume_id)
aws ec2 describe-snapshots --region "$AWS_REGION" --owner-ids self \
  --filters "Name=volume-id,Values=$data_volume_id" \
    "Name=tag:aws:dlm:lifecycle-policy-id,Values=$policy_id" \
    "Name=status,Values=completed" \
  --query 'reverse(sort_by(Snapshots,&StartTime))[].{id:SnapshotId,time:StartTime,encrypted:Encrypted}'
```

Rehearse recovery with an approved, isolated host and a new volume created from a
completed scheduled snapshot. Leave the live attachment and DNS in place. Use the
application image that matches the snapshot, a private project with isolated
database and storage paths, and disable external delivery. Start PostgreSQL and
confirm recovery completes. Run the health check, reprocess a restored upload,
and replay a retained result.

Record the snapshot age, restore duration, image revision, and those results in the
private operator record. Schedule retention and
alarm checks after the first week. The scheduled copies share the production
account's administration, so keep separately administered recovery as a distinct
control.

## SQL backup retention

The S3 lifecycle rule expires current versions after 28 days. At expiration S3 adds a
delete marker and keeps the dump as a noncurrent version. S3 deletes that version 7 days
later, 35 days after upload. S3 rounds lifecycle dates up to midnight UTC
and can finish a deletion later; see [S3 lifecycle timing](https://docs.aws.amazon.com/AmazonS3/latest/userguide/troubleshoot-lifecycle.html).
If the rule changes, update the [privacy notice](https://fermplot.com/privacy).
