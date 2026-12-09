# Scientific-data release rehearsal — 2026-09-05

This release needs an explicit maintenance window. The backup starts on
`pre_user_20260827_01`; the full chain includes large updates before the unit
migration. The isolated backup rehearsals are recorded below. Mac and Linux runs
have separate timings and settings; neither host establishes a downtime or memory
capacity forecast for beta's t4g.medium and gp3 volume.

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
repair historical curated time-series rows. Reprocessing a source whose stored
parser profile is supported uses the persisted mapping resolution and the adopted
catalog. Explicit unresolved symbols remain unresolved, and an absent unit may
adopt the selected metric default only under the existing ingestion policy.

The restored legacy sources retain `fermplot_csv_legacy_v1` /
`legacy_pandas_infer_utc_v1`. The current parser deliberately refuses that profile
with `source_interpretation_unsupported`; ordinary reprocessing cannot repair those
historical time-series generations. Do not relabel an immutable source profile or
retry it expecting a different result. A reviewed new upload creates a new source
under the current interpretation and is a separate scientific action, not an
in-place legacy repair. Review the resulting mappings, coordinates and overlap with
existing data before publishing it. A supported legacy replay or an explicit
reinterpretation workflow remains follow-up work.

From a local checkout with `MIGRATION_DATABASE_URL` explicitly exported for the
intended database:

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
   Reserve space for the restored database, update/index growth, WAL, a local copy
   of the database dump, uploads, and container images. Recheck against the final
   rehearsal peak below.
   These are deployment instructions; this review changed no beta volume.
3. Block external traffic and stop/drain application writers and workers. In
   `/srv/fermplot/deploy`, use the compose files and `.env.prod` described in
   [deployment](deploy-production.md): stop `nginx`, `backend` and `worker`, keeping
   `db` running. Confirm no old application transaction or worker attempt remains.
   Resolve a stuck attempt using the worker runbook before migration; a healthy
   heartbeat alone does not prove useful progress. Take the final backup after drain,
   record its checksum and verify a restore before proceeding.
4. Run two one-off migration commands with the same pinned backend image and owner
   migration DSN: first `alembic upgrade lease_token_20260904_01` (0014), then
   `alembic upgrade head` (`sample_imports_20260905_01`, 0015). This is the sequence
   measured by the restored-backup rehearsal. Keep writers and traffic stopped
   throughout both stages. Bypass the ordinary entrypoint when running each explicit
   migration so it cannot also start the API. The first invocation commits before
   the second begins; this boundary is part of the release procedure. Record wall
   time, errors, free space and database/WAL sizes throughout both stages. Do not
   restart traffic merely because one stage completed. Verify the final revision
   with `alembic current` and `alembic check`; never stamp or edit migration history.
   Set and verify the migration session's `statement_timeout` and `lock_timeout`
   before both invocations; Alembic does not configure them. To match this supervised
   rehearsal, pass `PGOPTIONS='-c statement_timeout=0 -c lock_timeout=0'` to each
   one-off migration container and verify both `SHOW` values using the same owner
   DSN and session options. These disabled limits allow the measured long statements
   to finish while operators monitor progress and blockers. If the maintenance plan
   uses finite limits, choose them with the measured statement durations and beta's
   capacity in mind. Do not change global settings or the application's worker
   timeouts for this operation.
5. Preview and apply the reviewed canonical plan using the same pinned image and
   owner DSN. Mount the reviewed JSON plan read-only for the one-off command. Compare
   row counts and reported-value/sample-identity checksums before and after; repeat
   the command and confirm zero changed runs/catalog changes. Inspect canonical
   status counts and unresolved/absent mapping counts. Any refusal keeps maintenance
   in place and requires reviewing the plan or missing reported provenance.
6. Verify a representative time-series source and an assay source on the restored
   rehearsal copy first. Check the stored parser profile before reprocessing; the
   legacy profile above must fail without replacing the prior generation or changing
   its scientific data. Exercise supported ingestion and reprocessing separately
   using a new source with reviewed interpretation. Verify its generation becomes
   current, unrelated and manual results survive, sample IDs are stable, canonical
   values/units agree, and no duplicate source generation appears. Do not use an
   unreviewed bulk reprocess as a substitute for inspecting historical unit-resolution
   states.
7. Start the pinned backend and confirm its health and schema checks, then the worker
   and frontend. Test one default and diagnostic run view, both chart layouts,
   comparison, mapping state visibility, and an export. The new immutable read
   representation uses the catalog digest plus run revision; clients must load the
   new frontend bundle and rebuild old in-memory/query caches. Require a full reload
   of clients open during maintenance, and retire any older cached representation
   or pinned link that lacks the new identity. Reopen traffic only after these checks.
8. On migration or adoption failure, retain logs and the original backup, keep writers
   stopped, and inspect the current stamp. The catalog command is atomic. A failure
   in the second migration invocation can leave the first stage committed at 0014.
   This release uses one transaction per invocation; inspect the actual stamp and
   failure before deciding whether a retry is valid. Recovery across a schema change uses a verified
   backup restore into an isolated/replacement database and the matching old image.
   Never use a downgrade, baseline rewrite, or code-only rollback across the revision
   boundary. Recheck restored counts and health before reopening traffic.

## One-off production commands

The production runner image contains Python, the application and Alembic; it does
not contain the checkout's Makefile or uv project. Run these commands from
`/srv/fermplot/deploy` after the drain and backup steps above. Set `IMAGE_TAG` in
`.env.prod` to the reviewed immutable `sha-...` release tag, and place that release's
reviewed plan at `/srv/fermplot/deploy/canonical-unit-plan-20260905.json`, readable by
the container user. The backend service inherits the owner `MIGRATION_DATABASE_URL`
from `.env.prod`; these commands do not substitute the application-role DSN.

```sh
set -e
cd /srv/fermplot/deploy
unset IMAGE_TAG
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml config --images
```

Confirm the image listing names the selected release before continuing. Verify
the owner connection's timeout settings without printing its DSN:

```sh
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  run --rm --no-deps -e PGOPTIONS='-c statement_timeout=0 -c lock_timeout=0' \
  --entrypoint python backend -c '
import os
from sqlalchemy import create_engine, text
with create_engine(os.environ["MIGRATION_DATABASE_URL"]).connect() as connection:
    for name in ("statement_timeout", "lock_timeout"):
        print(name + "=" + str(connection.execute(text("SHOW " + name)).scalar_one()))
'
```

Both values must match the chosen maintenance settings before starting the two
migration invocations:

```sh
set -e
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  run --rm --no-deps -e PGOPTIONS='-c statement_timeout=0 -c lock_timeout=0' \
  --entrypoint alembic backend upgrade lease_token_20260904_01

docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  run --rm --no-deps -e PGOPTIONS='-c statement_timeout=0 -c lock_timeout=0' \
  --entrypoint alembic backend upgrade head

docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  run --rm --no-deps -e PGOPTIONS='-c statement_timeout=0 -c lock_timeout=0' \
  --entrypoint alembic backend current

docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  run --rm --no-deps -e PGOPTIONS='-c statement_timeout=0 -c lock_timeout=0' \
  --entrypoint alembic backend check
```

The first command must succeed before the second; the final stamp must be
`sample_imports_20260905_01`. Both one-off containers bypass API startup and leave
the stopped services stopped.

Preview the adoption, review its counts, then apply it with the same image and plan:

```sh
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  run --rm --no-deps -e PGOPTIONS='-c statement_timeout=0 -c lock_timeout=0' \
  --volume /srv/fermplot/deploy/canonical-unit-plan-20260905.json:/run/canonical-unit-plan.json:ro \
  --entrypoint python backend -m app.db.adopt_canonical_units \
  --plan /run/canonical-unit-plan.json --actor release-operator
```

Review the preview's catalog changes, affected runs and assay counts before applying:

```sh
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  run --rm --no-deps -e PGOPTIONS='-c statement_timeout=0 -c lock_timeout=0' \
  --volume /srv/fermplot/deploy/canonical-unit-plan-20260905.json:/run/canonical-unit-plan.json:ro \
  --entrypoint python backend -m app.db.adopt_canonical_units \
  --plan /run/canonical-unit-plan.json --actor release-operator --apply
```

Repeat the apply command once to verify an empty catalog change list and zero
changed runs. The catalog command sets its own five-second lock timeout inside its
transaction. Keep traffic and workers stopped until the remaining acceptance and
cache-invalidation steps pass.

## Rehearsal evidence

The completed rehearsal used the 2026-09-05 backup (1,008,957,654 compressed bytes)
and release code `69ba373d`. Restore finished successfully in 299.02 seconds with
`psql` stopping on SQL errors. The isolated server was PostgreSQL 16.14 on an
Apple M2 Max Mac with 32 GiB RAM, a private Unix socket and no TCP listener.
No production service, database, volume or image was changed.

| Operation | Measured elapsed time | Result |
| --- | ---: | --- |
| Restore | 299.02 s | Success |
| Baseline through 0014, one transaction | 28,389.45 s (7 h 53 min 9 s) | Success |
| 0015, separate transaction | 1.19 s | Success |
| Alembic schema check | 0.68 s | Success |
| Catalog preview / apply / no-op replay | 9.99 / 24.52 / 6.07 s | Success |
| Pre-adoption / post-adoption inventories | 39.04 / 27.62 s | Success |
| Current-profile real-file initial worker / reprocess | 71.94 / 54.23 s | Success |
| Synthetic assay/manual verification command | 1.57 s | Success |

The supervised interval from the initial migration transaction at
`2026-09-05T17:51:55.823107Z` to successful final verification at
`2026-09-06T01:57:48.611873Z` was **29,152.79 seconds (8 h 5 min 53 s)**. This includes
the legacy-profile investigation and correction of a scratch verifier's invalid
curated-lineage field; the new source had already published and was resumed without
a duplicate upload. Restore is separate. This is the observed rehearsal maintenance
path, not a service-outage measurement on beta or a proposed beta window.

The run-origin revision alone logged 20,430.425 seconds. Its boundary update was
observed active for at least 204 minutes; the next observed large statement began
within 210 minutes of its start, including intervening migration work. It was doing
I/O without lock blockers. The original transaction was allowed to finish normally.
The long duration is an operational finding even though the migration succeeded.

The Mac began with `random_page_cost=4`; the isolated cluster was reloaded to the
production compose value `1.1` at `2026-09-05T21:33:48.759Z`. The active statement
kept its existing plan, and cached plans could retain their earlier choices.
Consequently these are mixed-setting timings. Other recorded settings included
`work_mem=4096kB`, `maintenance_work_mem=65536kB`, `shared_buffers=128MiB` and
`max_wal_size=1024MB`. Both statement and lock timeouts were zero. Neither this
shared host nor its memory measurements proves that beta's 4 GiB instance can run
the release within a particular time or memory budget.

### Storage coverage and headroom

Database/WAL/free-space samples covered the entire first migration invocation at
roughly one-second intervals (27,704 samples, largest gap 3.51 seconds). Database
size grew from 8.531 GiB to a sampled peak of **27.486 GiB**; WAL peaked at **1 GiB**,
and filesystem free space reached a sampled minimum of **55.086 GiB**.

Across the recorded migration and follow-up segments, the observed database maximum
was 27.534 GiB and the minimum free space was 53.685 GiB. Follow-up database/WAL
sampling stopped on the two probe failures and resumed afterward; these segments
do not establish uninterrupted coverage during the investigations.

A separate allocated-cluster sampler included WAL and temporary files. It started
68 minutes 57 seconds after the first transaction began and ran continuously from
`2026-09-05T19:00:52.450829Z` through `2026-09-06T01:57:49.470007Z`: 4,988 samples,
largest gap 5.185 seconds, observed maximum **28.747 GiB**. This is a late-period
sampled maximum, not a whole-run peak. Do not add WAL again to that cluster figure.
It excludes the compressed backup, source uploads, application images and other
host data. The increase and these coverage limits make beta's former 4.5 GB free
inadequate evidence of headroom; retain the volume expansion and preflight checks
above. Rehearsal storage measurements are not a capacity guarantee.

### Data checks

Baseline counts survived the migration: 3 users, 1,010 runs, 18,106 samples,
134,283 assays, and 6,247,992 rows in each of normalized and curated measurements.
The resulting 20,672 mappings were 18,654 resolved and 2,018 absent; normalized rows
were 5,671,937 resolved and 576,055 absent. Neither had unresolved or incompatible
states in this backup. There were no confirmed mappings, so confirmed-operator-unit
preservation is covered by integration fixtures rather than a nonempty backup case.
There were 1,000 declared run origins, 10 absent origins and 1,010 relative-frame
sources. Adoption preserved these counts and states.

Catalog adoption produced 39 metric revisions, recovered reported units and canonical
values for 129,801 assays, preserved 4,482 unitless Foam Proxy results, incremented
1,000 run revisions and appended 1,039 audit records. Replay reported no catalog
changes and zero changed runs. Reported assay values/lineage and sample identities
had identical pre/post-adoption digests. Those digests begin after migration;
comparison to the backup baseline establishes counts, not a whole-backup value hash.

The representative legacy source failed with `source_interpretation_unsupported`
at parse and became terminal `dead_letter`, with completion set and all lease fields
cleared. Its failure preserved measured scientific counts, revision totals, mapping
and origin states, and assay/sample digests. A full measurement-content digest was
not captured before that attempt. This confirms a safe refusal, not successful
legacy replay.

The exact checksum-verified CSV bytes were then uploaded through the normal upload
function into a **new run and current-profile source**. Initial publication produced
2,021 curated rows; reprocessing retained the digest of metric, unit, relative and
absolute time, numeric value and quality. It advanced the run revision once and
left one current generation. All 134,283 historical assays and 18,106 samples kept
their post-adoption reported-value/identity digests; canonical assay fields also
remained unchanged during reprocess. This new-source check does not establish an
in-place repair path for the original legacy source.

The backup contained no assay-kind source or manually entered assay case. A separate
synthetic assay CSV on the restored database exercised the real worker twice:
two stable sample IDs, two imported results with matching canonical values/units,
one preserved manual result, one current generation and exactly one revision advance
on reprocess. Focused integration tests additionally cover historical manual
conversion and rollback after the final catalog audit.

A second isolated Ubuntu/PostgreSQL 16.15 run used `random_page_cost=1.1` from the
start on a six-core i5-8600K with 32 GB RAM. Restore passed in 283.97 seconds, and
its run-origin diagnostics matched the Mac. It was intentionally stopped during
0013 after the Mac proof passed; its first migration transaction did not commit,
and it supplies no additional completed rollout proof. Its whole-cluster sampler
had a recorded 148-second gap during WAL recycling, while the database/WAL sampler
continued. These partial measurements were retained separately. Both temporary
clusters and their backup/source copies were removed; shared services were preserved.

Raw backup contents, credentials, database files, source payloads and logs are not
committed. Compact redacted measurements and assertion results were retained
separately for review.
