# Google Cloud demo host

Single Compute Engine VM in Oregon running the production Compose stack with Cloud Logging
and Monitoring; AWS supplies SES, S3 backups, and the backup alarm after cutover, while
`infra/alpha` owns public DNS.

| Phase | Incoming traffic | AWS access on VM | Removal |
| --- | --- | --- | --- |
| `rehearsal` | Operator SSH | None | Disposable simulated data only |
| `candidate` | Operator SSH | SES + backup writes to `gce-check/` | Protected |
| `live` | Operator SSH + Cloudflare HTTPS | SES + backup writes to `alpha/` | Protected |

Require separate approvals for rehearsal, candidate access/data, DNS switch, and
retirement. Never downgrade a protected deployment to `rehearsal`.

## Provisioning and bootstrap

Keep Terraform inputs and state in a mode-`0700` `$private` directory outside the checkout
(never pass secrets to Terraform; use separate state for disposable rehearsal vs
candidate/live). For `rehearsal`, set `cleanup_alert_epoch` ≥ 2 hours before the deadline
(VM + boot disk auto-delete 1 hour after alert; still run `terraform destroy` to clean up
the data disk, address, network, and grants).

```sh
umask 077
terraform init -reconfigure -backend-config="path=$private/terraform.tfstate"
terraform plan -var-file="$private/inputs.tfvars" -out="$private/stage"
```

Review every saved plan before applying. After verifying the SSH host key and blank data
disk serial, install Cloudflare Origin CA certs for `candidate`/`live`
([`deploy-production.md#slot-rebuilds-and-first-deploy`](../../docs/ops/deploy-production.md#slot-rebuilds-and-first-deploy)),
verify the bootstrap script against this checkout, and run once on a blank disk:

```sh
curl -fsS -H 'Metadata-Flavor: Google' \
  http://metadata.google.internal/computeMetadata/v1/instance/attributes/bootstrap -o bootstrap.sh
sudo bash bootstrap.sh --initialize-empty-disk
```

Stage Compose/deploy files and create a fresh mode-`0600` `.env.prod` (never copy AWS
`.env.prod`; omit `FERMPLOT_LOG_GROUP`, set `EMAIL_BACKEND=disabled` until cutover). For
private smoke, temporarily append `http://127.0.0.1:8081` to `ALLOWED_ORIGINS` via SSH
tunnel and remove it before public exposure.

## Private rehearsal

Test with an empty DB, simulated data, and rehearsal credentials only (never run AWS
upload commands on a rehearsal host). Ensure the backend group can read staged unit plans
and corpus directories, then load studies via the detached runner and verify exit `0` in
`~/import-studies.log.exit` before authoring boards:

```sh
umask 077
./scripts/ops/detached.sh import-studies docker compose --env-file .env.prod \
  -f docker-compose.base.yml -f docker-compose.prod.yml exec -T backend \
  python -m app.db.load_demo_corpus --manifest /corpus/alpha_studies/manifest.jsonl \
  --workspace alpha-studies --progress-every 10
```

Verify `app.db.alpha_smoke --demo-readiness`, numeric reference checks on amd64, backup
and restore round-trips, denied metadata access from containers, reboot persistence,
`fermplot-check.timer` heartbeat/alerting, and 5xx/slow-request alerting; then destroy the
rehearsal state and confirm all resources are gone.

## Candidate restore, traffic cutover, and rollback

Before copying personal data, update the privacy notice and verify paid billing and log
retention. On a fresh `candidate` VM, configure AWS web-identity mail env vars
(`AWS_ROLE_ARN`, `AWS_WEB_IDENTITY_TOKEN_FILE=/app/data/mail.jwt`,
`AWS_EC2_METADATA_DISABLED=true`, `AWS_REGION=us-east-1`,
`EMAIL_SES_CONFIGURATION_SET=fermplot-beta`), rehearse a logical restore per
[`deploy-production.md#backups-and-restore`](../../docs/ops/deploy-production.md#backups-and-restore)
(on a fresh host, start only `db` and create the `fermplot_app` role first so plain-dump
`GRANT` statements succeed, matching `scripts/ops/pg-restore-rehearsal.sh`),
copy quiesced storage/data/corpus/data-generation (excluding `mail.jwt`, `.identity.*`,
and live `pgdata`), run `deploy.sh`, enable `fermplot-check.timer`, and test
`sudo fermplot-identity backup --suffix <unique>` (verifying `gce-check/` upload,
CloudTrail TLS evidence, and `pg-restore-rehearsal.sh` without touching `alpha/`).

**Cutover:** freeze AWS (stop Compose nginx → 503 maintenance, drain jobs, stop writers,
disable AWS backup schedule), take final verified SQL dump + files, restore onto GCE,
enable SES, remove tunnel origin, switch GCE to `live`, and apply an in-place
`cloudflare_record.alpha[0]` DNS update in `infra/alpha` (`dns_cutover=true`,
`gcp_origin_ipv4 = origin_ipv4`). Verify routing, TLS, smoke, mail, `fermplot-check.timer`,
and enable `fermplot-backup.timer` on GCE only.

**Rollback:** treat any writer start on GCE as requiring reconciliation. Stop GCE nginx,
drain writers, disable its backup timer, restore a verified dump + files back to AWS if
GCE took writes, revert `gcp_origin_ipv4 = null` in `infra/alpha`, return GCE to
`candidate`, and restore the AWS backup schedule. Never destroy `infra/alpha` when
retiring compute.
