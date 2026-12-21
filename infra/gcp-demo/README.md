# Google Cloud demo host

One Compute Engine VM runs the production Compose stack in Oregon. PostgreSQL,
the API and worker use the same disk. Cloud Logging and Monitoring handle logs
and checks. The existing AWS account supplies SES, S3 and the backup alarm after
migration. The alpha Terraform root owns the only public DNS record for alpha.

| Explicit phase | Incoming traffic | AWS access on the VM | Removal |
| --- | --- | --- | --- |
| rehearsal | Operator SSH | None | Disposable simulated data only |
| candidate | Operator SSH | SES and backup writes to gce-check/ | Protected |
| live | Operator SSH and Cloudflare HTTPS | SES and backup writes to alpha/ | Protected |

Require separate approvals for the private test, candidate access and data,
traffic switch, and retirement. Changing the phase never switches DNS. Never
downgrade a protected deployment to rehearsal.

## Provision an approved phase

### Project access

Verify the dedicated USD project and credit-bearing account, Service Usage API,
operator email, project audit logs and 30-day default log retention. Verify the
current AWS account ID. Use Application Default Credentials with
`serviceusage.services.use`, API enablement, network, VM, IAM, logging,
monitoring and billing budget permissions. The AWS provider checks operator
credentials. Only candidate and live need permission to manage AWS roles.

### Terraform state and deadlines

Set `private` to a mode 0700 directory outside the checkout. Put project,
billing_account (bare ID), aws_account, phase, alert_email, operator_cidr (one
IPv4 /32) and ssh_public_key (Ed25519) in its inputs.tfvars.

For rehearsal, set `cleanup_alert_epoch` to an absolute Unix timestamp in seconds
at least two hours before the approved deadline. Monitoring emails the operator
at that time. Compute Engine deletes the disposable VM and boot disk one hour
later, even if the operator disconnects. Keep the original deadline on retries.

Arrange a separate Terraform teardown before the alert, independent of test
success. Verify the remaining data disk, address, network and access grants
are gone. The VM deletion rule alone does not remove them.

The deploy account has root privileges. Never pass secrets to Terraform. From
this directory use a distinct state for the disposable rehearsal. Keep the
candidate state for live.

```sh
umask 077
terraform init -reconfigure -backend-config="path=$private/terraform.tfstate"
terraform plan -var-file="$private/inputs.tfvars" -out="$private/stage"
```

### Plan review

Review and apply only an approved saved plan. Stop for unexpected grants,
replacements, billing links or other workloads. Check the budget and email
channel. The budget sends alerts on gross spend. It cannot stop charges. Check
metric descriptor propagation before retrying any failed alert creation.

### SSH and certificates

Verify the SSH host key via the Google console. Connect as fermdeploy using a
new alias and the origin_ipv4 output. Verify the attached disk serial against
the new blank Terraform disk. A rehearsal generates local TLS. For a candidate
first generate a fresh key and install the [Origin CA
certificate](../../docs/ops/deploy-production.md#origin-ca-certificate) and
matching CA root at /etc/ssl/cloudflare/origin-ca.pem.

### Disk initialization

Fetch the reviewed bootstrap on the VM. Compare it with this checkout. Use the
initialization argument once on a confirmed blank disk only. Rerun without the
argument for host updates during maintenance. Reconnect for Docker group
membership.

```sh
curl -fsS -H 'Metadata-Flavor: Google' \
  http://metadata.google.internal/computeMetadata/v1/instance/attributes/bootstrap -o bootstrap.sh
sudo bash bootstrap.sh --initialize-empty-disk
```

### Release configuration

Stage the exact AWS release's Compose and deploy files using the new SSH alias
and its published amd64 images. Follow [first
deploy](../../docs/ops/deploy-production.md#d-first-deploy) through env setup.
Create a mode 0600 .env.prod with fresh passwords and JWT signing key. Keep the
production origin, demo and feature settings, omit FERMPLOT_LOG_GROUP and set
EMAIL_BACKEND=disabled.

For private smoke, append http://127.0.0.1:8081 to ALLOWED_ORIGINS and tunnel
local 8081 to VM loopback 8080. Use separate test credentials and journals.
Remove the extra origin and recreate the API before exposure. Never copy
.env.prod.

## Private rehearsal

Start with an empty database and simulated data. Follow the [demo setup](../../docs/ops/deploy-production.md#e-first-administrator-then-the-demo-corpus)
and [slot procedure](../../docs/ops/empty-database-bootstrap.md) using only
test identities, local SQL dumps and the rehearsal alias. For a slot test,
forward a different local port to the second stack and trust its exact origin.
Never use the AWS upload commands in those guides on a rehearsal host.

Verify that the backend user can read the canonical unit plans and traverse
the synthetic corpus directories. A private local umask can leave the files
readable only by the deploy user after transfer. Grant the backend group read
access to those inputs and search access to their directories.

After the dry run, use the existing detached runner in the VM deploy directory.
It saves the import result on the host even when the SSH observer disconnects.

```sh
umask 077
./scripts/ops/detached.sh import-studies docker compose --env-file .env.prod \
  -f docker-compose.base.yml -f docker-compose.prod.yml exec -T backend \
  python -m app.db.load_demo_corpus --manifest /corpus/alpha_studies/manifest.jsonl \
  --workspace alpha-studies --progress-every 10
```

On reconnect, check `~/import-studies.log.exit` and the load summary in
`~/import-studies.log`. A missing exit file means completion is unconfirmed.
Require exit 0 and zero failures before [authoring studies and boards](../../docs/ops/empty-database-bootstrap.md#7-experiments).
If a load failed, check the ledger with the dry run and choose a new log name
for the resumed load. Use the rehearsal alias and `.env.prod` for this stack.

Run the author tools from the matching release with the same tunnel port,
credentials and journals after any interruption. Keep separate output and exit
status for each stage. A study batch with no progress for ten minutes leaves
its session alive. Check the jobs before replaying the journal. Require both
author tools' `--verify` checks before timing the visitor demo.

* Run `app.db.alpha_smoke --demo-readiness` through the tunnel. Compare
  latency, rebuild time, RAM, swap and storage with AWS. Recompute numeric
  reference cases on amd64. Rehearse restoring SQL and files in both directions.
* Verify external DNS in the API and denied HTTP and HTTPS metadata access in
  all containers. Reboot and verify the mount guard, TLS and service health.
  Enable fermplot-check.timer and run fermplot-check.service. Verify a passing
  heartbeat in Monitoring, stop the API to test detection, then restore it.
  Confirm the missing-check alert and recovery after withholding checks.
* Send labeled test access records for a 503 and a slow 200. The request
  alert fires when two requests within five minutes return 5xx or take at least five seconds.
  Check swap before and after a full scan and repeat a cold run-detail read.
  Check Docker logging, application errors and measured telemetry volume.
* End the test with a reviewed destroy plan for only the disposable state.
  Verify the VM, disks, address and temporary grants are gone. APIs remain
  enabled. Check delayed charges and confirm the public demo still runs on AWS.

## Prepare a candidate

Before copying personal data, approve and update the [privacy notice](https://fermplot.com/privacy)
and verify log location and retention. Require paid billing continuity beyond
the trial before public use. Stop if users depend on uploaded or retained files
until those files have tested off-host recovery. SQL excludes them.

### Storage and email

Check S3 public block, encryption, versioning, 28-day current and 7-day
noncurrent retention, the backup alarm, SES identity and TLS configuration.
Apply only the approved CloudTrail selector extension in ../account-audit.
Provision a fresh candidate. In .env.prod set AWS_ROLE_ARN to mail_role,
AWS_WEB_IDENTITY_TOKEN_FILE=/app/data/mail.jwt, AWS_EC2_METADATA_DISABLED=true,
AWS_REGION=us-east-1 and EMAIL_SES_CONFIGURATION_SET=fermplot-beta.

### Restore

Rehearse a consistent
[restore](../../docs/ops/deploy-production.md#i-backups-and-restore). Start only
db. Create fermplot_app for grants. Stream a verified logical dump from the
operator to the empty fermplot database with pipefail and ON_ERROR_STOP.

Copy storage, backend-data excluding mail.jwt and .identity.*, corpus and
data-generation from the same quiesced source over SSH. Preserve file
permissions and remap deploy ownership. Never copy live pgdata. Restart
fermplot-mail.service, run deploy.sh, check counts, invariants, checksums and
retained results.

Run `sudo systemctl enable --now fermplot-check.timer` after deployment.
Start `sudo systemctl start fermplot-check.service` and confirm a passing
heartbeat in Monitoring before proceeding. Repeat private health and smoke tests.

### AWS access checks

Confirm STS identity inside the backend, denial across the two AWS roles, token
renewal across expiry and approved test mail delivery. Only the API should see
mail.jwt. Keep scheduled uploads disabled.

Run `sudo fermplot-identity backup --suffix <unique>` and confirm the gce-check/
object and Prefix=gce-check heartbeat.

Verify [CloudTrail TLS
evidence](../../docs/ops/hybrid-transport.md#backup-uploads). Rehearse the exact
downloaded object with FERMPLOT_BACKUP_FILE and
scripts/ops/pg-restore-rehearsal.sh. Require no change to the alpha heartbeat.

### DNS review

Require live DNS read and edit permissions. Back up both states and the current
proxied A record. Verify strict TLS, HTTPS redirect, redirects for other names,
API cache bypass and Cloudflare source ranges. In ../alpha set gcp_origin_ipv4
explicitly to null for AWS and require a clean baseline. Review the future
in-place DNS update and its reverse. Stop on replacement.

## Approved traffic window

### Freeze the AWS deployment

Pause deploys, swaps and competing applies. Save the AWS SSH alias separately.
Stop the AWS Compose nginx to serve host maintenance and verify 503. Drain jobs,
stop API and worker, and disable the AWS backup schedule. Check no upload is
running.

Take a final verified SQL dump and matching files. Keep AWS frozen. Repeat the
clean restore and private tests. Enable SES and remove the tunnel origin. Keep
GCE HTTPS closed until verified.

### Change the origin

Treat the first start of any writer on the final restored database as the point
that requires reconciliation on rollback. This includes smoke sign-in. Apply the
approved live phase, verify only Cloudflare can reach HTTPS and confirm the
backup prefix changed. In ../alpha retain dns_cutover=true, set gcp_origin_ipv4
to origin_ipv4 in private inputs and apply only a reviewed in-place
cloudflare_record.alpha[0] change. Preserve proxy and TTL.

### Verify live traffic

Confirm routing in GCE logs, client IP, TLS, root 200, /api/auth/me 401, public
uptime checks, full smoke and mail. Repoint the fermplot-alpha SSH alias and
verify the server fingerprint before resuming releases. Enable
fermplot-backup.timer only on GCE. Avoid duplicate daily keys.

Verify `fermplot-check.timer` is enabled and active after switching to live.
Run `sudo systemctl start fermplot-check.service` and check the new heartbeat.

Use `sudo fermplot-identity backup --suffix <unique>` for every pre-slot,
migration and alarm recovery dump on GCE. Refresh the mail service after slot
preparation, swap and rollback before reopening access. Check expiry and repeat
the host checks.

### Roll back

On failure stop GCE Compose nginx, drain and stop writers, disable its backup
timer and wait for any running backup. After any possible GCE writes, transfer a
verified logical dump and matching files back to a fresh database and
directories on AWS. Preserve both prior copies. Reconcile counts, checksums and
retained results before starting AWS. If reconciliation fails, stay in
maintenance.

Restore the AWS SSH alias. Set `gcp_origin_ipv4` explicitly to null and apply
the reviewed reverse DNS-only change. Confirm AWS serves public requests.

Apply a reviewed plan to return GCE to `phase = "candidate"` without replacing
the VM, address or disks. Confirm HTTPS ingress is gone and the backup role and
VM metadata restrict writes to `gce-check/`. Keep the GCE backup timer disabled.
Restore the AWS backup schedule and verify a single writer and backup schedule.
Repeat public smoke. Signing key changes require fresh sign-in and reissued
invites and reset links.

### Retire compute

Require a scheduled backup, verified restore and demo walk before proposing
retirement. Separate the DNS and retained AWS services from EC2 state, reconcile
old alarms and get approval before releasing any AWS resource. Never destroy the
alpha root to retire compute.
