# Historical scientific readiness

Use `make scientific-readiness` after reviewing and approving a pilot catalog plan
(`make pilot-catalogue`). The command requires explicit `MIGRATION_DATABASE_URL` and
`UPLOAD_STORAGE_DIR` matching the target workspace and never defaults to the application
database.

## Inventory

```sh
make scientific-readiness READINESS_ARGS='--workspace WORKSPACE_UUID --plan /private/pilot.json --output /private/inventory-new'
```

Read-only inventory (default / `--dry-run`) scans in a repeatable-read snapshot into a new
private directory and classifies observations without writing data:

- **`safe`:** creation evidence or retained source values prove the approved conversion.
- **`repairable`:** retained source bytes match their checksum and an approved mapping
  supports queued reprocessing.
- **`withheld`:** evidence does not support admission (or row is outside the pilot plan).
- **`unresolved`:** retained source bytes are unavailable.

Missing units are never assumed unless the approved plan specifies
`absent_unit: adopt_canonical` and the metric carries its canonical default.

## Reviewed apply and optional repair

Review the manifest and its digest, drain active ingestion on the target sources, then
apply:

```sh
make scientific-readiness READINESS_ARGS='--workspace WORKSPACE_UUID --plan /private/pilot.json --apply /private/inventory-new/MANIFEST_DIGEST.json --expected-digest MANIFEST_DIGEST --actor "Reviewer name" --reason "Reviewed retained source evidence"'
```

Apply rechecks the catalog, plan, manifest, current run revision, and per-record evidence
digests under source and run locks, committing admission/containment, run revision
advance, and audit rows together without mutating values or mappings. Any changed
assumption fails the batch whole.

Add `--enqueue-repair` to queue source reprocessing for eligible sources; unsafe rows
stay contained until the new generation commits. Re-run inventory after each changed run
batch (apply refuses manifests from older run revisions) and after repairs finish.

## Superseded evidence restamp

When channel evidence carries an older catalog fingerprint whose unit meaning still holds,
preview and restamp per workspace:

```sh
make scientific-readiness READINESS_ARGS='--workspace WORKSPACE_UUID --plan /private/pilot.json --restamp-dry-run'
make scientific-readiness READINESS_ARGS='--workspace WORKSPACE_UUID --plan /private/pilot.json --restamp-apply --actor "Operator name" --reason "Superseded catalogue digest"'
```

Restamp updates a channel's fingerprint only when the metric is in the approved plan,
header units re-resolve under current aliases, all reported values re-convert to stored
values, and any cross-unit channel has at least one finite non-zero value. Channels that
fail stay stale and require reviewed apply/repair above.

Check total stale readings across non-archived workspaces after a deploy:

```sh
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  exec -T backend python -m app.db.seeds.runner stale-count
```

## First install and upgrades

New lab and development installs use the reviewed [release decisions](../../backend/app/db/seeds/starter.json)
on the first metric seed. Unit entries give dimension, root symbol, multiplier and offset.
The release activates the reviewed rates in the same transaction. Foam proxy has no
canonical unit and stays outside the plan.

The first lab workspace and seeded development workspaces get a 2 GiB allowance for
retained results after a volume measurement. Writes must leave 1 GiB free. Existing
storage plans remain in effect. With less than 3 GiB available, setup creates the
administrator and prints the measurement and apply commands for a smaller allowance.
Run them with the migration database connection and the backend's upload volume.

Upgrades keep the selected registration, including an untouched release plan. New or
changed definitions wait for review. In **Metrics**, an installation administrator can
approve a metric's default unit and decide how to handle missing file units. The new
registration retains the other current approvals. Renewing a metric with unchanged
units retains its reviewed sources and rate relationships. Metrics lists the accepted
file units. Use a reviewed plan file to extend them or add rates or repeat limits.
Previous registrations remain in the audit history. Airflow in vvm has no gas reference
conditions and cannot supply a gas balance.

## Pilot plan reactivation

Previews and refresh jobs require an active plan and current approvals for their inputs.
A changed conversion withholds the metrics that depend on it. When
`alpha_smoke` exits `3` (`pilot plan current` fails), inspect the live snapshot first
(using `dcp` from [`deploy-production.md`](deploy-production.md#stack-and-health-checks),
i.e. `docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml`):

```sh
dcp exec backend python -m app.db.pilot_catalogue                                         # snapshot + digest
docker cp pilot-plan.json "$(dcp ps -q backend)":/tmp/
dcp exec backend python -m app.db.pilot_catalogue --plan /tmp/pilot-plan.json             # validate
dcp exec backend python -m app.db.pilot_catalogue --plan /tmp/pilot-plan.json --register --activate --actor "<operator>"
# Only if the plan does not already carry rate approvals (preview first, then apply):
dcp exec backend python -m app.db.rate_activation --actor "<operator>" --reviewer "<operator>"
dcp exec backend python -m app.db.rate_activation --actor "<operator>" --reviewer "<operator>" --apply
```

If the catalog digest is unchanged, re-register and activate the existing plan file; if
the digest changed, review the new snapshot and update `expected_catalogue_digest` (and
any affected rows) before registering. Alpha's plan approves canonical metrics (with `pH`
and `OD600` at `absent_unit: adopt_canonical` and `NL/min 0°C 1 atm` approved for
`airflow_lpm`). Re-run `app.db.alpha_smoke` afterward.
