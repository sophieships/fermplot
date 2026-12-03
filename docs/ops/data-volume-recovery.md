# Data-volume snapshots and recovery

The SQL dumps exclude uploads and retained inputs. The encrypted data volume holds
both those files and PostgreSQL. An EBS snapshot captures the volume at one point
in time. Snapshots taken while the stack is running are crash-consistent and need
PostgreSQL recovery on startup. Keep the nightly SQL dump and the separate
release snapshots required before storage changes.

To activate daily snapshots and the two backup alarms, set `backup_alert_email` in
the existing private Terraform variables. If the cron job overrides
`FERMPLOT_BACKUP_METRIC_REGION`, set `backup_heartbeat_region` to match. Review the plan
against the existing alpha state. The backup resources add the snapshot policy, its
role, and regional alarms and notification resources. A volume or attachment
replacement is a reason to stop. If an operator already created an alarm with the
same name, import it and review the notification change. After the reviewed apply,
confirm both SNS email subscriptions.

Data Lifecycle Manager starts a snapshot in the hour after 10:00 UTC and retains
the seven latest scheduled copies. The CloudWatch alarm watches completed
snapshots for this policy and alerts on 26 hourly periods without a completion.
It can enter alarm before the first completed snapshot. Confirm the first copy is
encrypted, matches the Terraform data volume, and returns the alarm to `OK`.

```bash
policy_id=$(terraform -chdir=infra/alpha output -raw data_snapshot_policy_id)
data_volume_id=$(terraform -chdir=infra/alpha output -raw data_volume_id)
aws ec2 describe-snapshots --region "$AWS_REGION" --owner-ids self \
  --filters "Name=volume-id,Values=$data_volume_id" \
    "Name=tag:aws:dlm:lifecycle-policy-id,Values=$policy_id" \
    "Name=status,Values=completed" \
  --query 'reverse(sort_by(Snapshots,&StartTime))[:7].{id:SnapshotId,time:StartTime,encrypted:Encrypted}'
```

Rehearse recovery with an approved, isolated host and a new volume created from a
completed scheduled snapshot. Leave the live attachment and DNS in place. Use the
application image that matches the snapshot, a private project with isolated
database and storage paths, and disable external delivery. Start PostgreSQL and
confirm recovery completes. Run the health check, reprocess a restored upload,
and replay a retained result. Record the snapshot age, restore duration, image
revision, and those results in the private operator record. Schedule retention and
alarm checks after the first week. The scheduled copies share the production
account's administration, so keep separately administered recovery as a distinct
control.
