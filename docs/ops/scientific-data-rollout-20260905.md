# Scientific-data release rehearsal — 2026-09-05

This release needs an explicit maintenance window. The backup starts on
`pre_user_20260827_01`; the full chain includes large updates before the unit
migration. The local rehearsal is recorded below. Its clock time is a measurement
on a shared Mac host, not a prediction for beta's t4g.medium and gp3 volume.

## Catalog decision and historical data

The reviewed [plan](canonical-unit-plan-20260905.json) names all 43 existing metric
codes and explicitly scopes adoption to all workspaces. It assigns canonical units
to 39 metrics, using the stored mappings and seeded metric definitions. It creates
no units or conversion chains. Existing beta units are independent roots, and the
historical values with those recorded header units need identity conversion. A future derived unit
must have a reviewed exact-ratio chain to the canonical root; a similar spelling
or dimension label is insufficient.

Four metrics deliberately retain no canonical unit: `ph`, `od_600` and `foam_proxy`
have absent reported units in the restored mappings; absence is not evidence for
a particular dimensionless unit. `airflow_lpm` has no historical mapped source and
its named L/min unit is absent from this catalog. This plan does not invent a unit
or assign an unreported one to historical assays. These choices preserve existing
visibility until their unit provenance is supplied.

`make canonical-unit-rollout` previews the entire change. `--apply` stages catalog
revisions, canonical assay values, one revision per changed run and scoped audit
records in a single transaction. It refuses a numeric historical result whose
reported unit cannot become the proposed canonical unit. A failure rolls everything
back; repeating a completed plan performs no writes. Raw assay values, sample IDs, source/job lineage and time-series measurements are
preserved. The legacy corpus writer retained explicit original column headers but
left all 134,283 assay `unit_id` fields null. For its source-owned `synthetic_csv`
results only, the command resolves the stored header through the same header parser
and unit resolver as ingestion and recovers a missing reported-unit ID before
canonical conversion. It never substitutes the selected metric default for missing
reported provenance. The 129,801 explicitly united rows can be recovered; the 4,482
Foam Proxy results have no unit and remain without a canonical unit. Audit records
name recovered unit counts and carry reported-value/canonical digests and the plan digest, rather than an oversized row dump.

The command repairs imported and manually entered historical assays. It does not
require assay source files to repair canonical values. It also does not silently
repair historical curated time-series rows: a subsequent source reprocess uses the
persisted mapping resolution and the adopted catalog. Explicit unresolved symbols
remain unresolved, and an absent unit may adopt the selected metric default only
under the existing ingestion policy. Review those states before reprocessing.

With `MIGRATION_DATABASE_URL` explicitly exported for the intended database:

```sh
make canonical-unit-rollout ROLLOUT_ARGS='--plan ../docs/ops/canonical-unit-plan-20260905.json --actor release-operator'
make canonical-unit-rollout ROLLOUT_ARGS='--plan ../docs/ops/canonical-unit-plan-20260905.json --actor release-operator --apply'
```

The migration database role must have catalog, assay, revision and audit permissions.
The apply command takes catalog and assay table locks with a five-second lock wait
limit and refuses running ingestion attempts. It belongs in the drained maintenance
window; it is not an online background repair.

## Production maintenance and recovery

1. Review the release commit, migration chain, canonical plan and rehearsal evidence.
   Run `make ci` and `make ci-scale` on the exact combined release commit. Publish
   pinned backend/frontend image tags before stopping service. Retain the currently
   deployed image tag and a restorable backup; do not rely on `latest` for recovery.
2. Increase beta's 20 GB data volume to 80 GB and grow the filesystem before the
   window. Verify filesystem free space, the mounted device and database/WAL usage.
   The previously observed 4.5 GB free is not demonstrated migration headroom.
   Reserve space for the restored database, update/index growth, WAL, retained backup,
   uploads, and container images; recheck against the final rehearsal peak below.
   These are deployment instructions; this review changed no beta volume.
3. Block external traffic and stop/drain application writers and workers. In
   `/srv/fermplot/deploy`, use the compose files and `.env.prod` described in
   [deployment](deploy-production.md): stop `nginx`, `backend` and `worker`, keeping
   `db` running. Confirm no old application transaction or worker attempt remains.
   Resolve a stuck attempt using the worker runbook before migration; a healthy
   heartbeat alone does not prove useful progress. Take the final backup after drain,
   record its checksum and verify a restore before proceeding.
4. Run the pinned backend image's `alembic upgrade head` as a one-off command with the
   owner migration DSN while writers remain stopped. Bypass the ordinary entrypoint
   when running the explicit migration so it cannot also start the API. Record wall
   time, errors, free space and database/WAL sizes throughout the entire chain. Do not
   restart traffic merely because one revision completed. Verify the final revision
   with `alembic current` and `alembic check`; never stamp or edit migration history.
5. Preview and apply the reviewed canonical plan using the same pinned image and
   owner DSN. Mount the reviewed JSON plan read-only for the one-off command. Compare
   row counts and reported-value/sample-identity checksums before and after; repeat
   the command and confirm zero changed runs/catalog changes. Inspect canonical
   status counts and unresolved/absent mapping counts. Any refusal keeps maintenance
   in place and requires reviewing the plan or missing reported provenance.
6. Reprocess a representative time-series source and an assay source on the restored
   rehearsal copy first. Verify the source's generation becomes current, unrelated
   and manual results survive, sample IDs are stable, canonical values/units agree,
   and no duplicate source generation appears. Do not use an unreviewed bulk
   reprocess as a substitute for inspecting historical unit-resolution states.
7. Start the pinned backend and confirm its health and schema checks, then the worker
   and frontend. Test one default and diagnostic run view, both chart layouts,
   comparison, mapping state visibility, and an export. The new immutable read
   representation uses the catalog digest plus run revision; clients must load the
   new frontend bundle and rebuild old in-memory/query caches. Require a full reload
   of clients open during maintenance, and retire any older cached representation
   or pinned link that lacks the new identity. Reopen traffic only after these checks.
8. On migration or adoption failure, retain logs and the original backup, keep writers
   stopped, and inspect the current stamp. The catalog command is atomic; Alembic's
   whole chain must be checked for committed autocommit revisions before deciding
   whether a simple retry is valid. Recovery across a schema change uses a verified
   backup restore into an isolated/replacement database and the matching old image.
   Never use a downgrade, baseline rewrite, or code-only rollback across the revision
   boundary. Recheck restored counts and health before reopening traffic.

## Rehearsal evidence

The final measured results and redacted evidence are added after the full restored
backup, migration chain, catalog adoption and source verification complete. Raw
backup contents, credentials, database files and logs are not committed.
