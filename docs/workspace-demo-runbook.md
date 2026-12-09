# Workspace Demo Data Runbook

This runbook rebuilds and validates the local Development Sandbox and Fictional
Company History workspaces. It keeps disposable acceptance resources separate
from the development database that holds user-facing demo data.

## Safety Boundaries

There are two independent database lanes:

- `TEST_DATABASE_URL` and `TEST_MIGRATION_DATABASE_URL` name one disposable
  database used only by `make acceptance`. Its name must match
  `^(test|fermplot_test)(?:_[a-z0-9]+)*$` (`_ALLOWED_DATABASE_NAME` in
  `backend/app/db/test_database.py`).
- `DATABASE_URL` and `MIGRATION_DATABASE_URL` name the development database used
  by demo seed, bootstrap, reset, inventory, and backup commands.

Never point either test URL at the development or demo database. The acceptance
guard rejects protected names, mismatched application/owner targets, routing
aliases, and targets that match `DEVELOPMENT_DATABASE_URL` or
`DEMO_DATABASE_URL`. It replaces ambient runtime URLs in its child processes.

## Essential Local Acceptance

Start PostgreSQL, install Bun, and export explicit disposable URLs. Docker exposes
the default development database on port 5532.

```bash
export TEST_DATABASE_URL='postgresql+psycopg://fermplot:fermplot@localhost:5532/fermplot_test'
export TEST_MIGRATION_DATABASE_URL="$TEST_DATABASE_URL"
make acceptance
```

The command follows these steps internally.

1. Validate the database identity before connecting.
2. Create temporary upload storage that the runner owns.
3. Run the selected backend workspace and persona profile and the controlled frontend workspace-switch tests.
4. Compare every public table count, the Alembic revision, sequence values, and upload directory contents with the freshly migrated baseline.
5. Repeat the complete pass once.
6. Reset and migrate the disposable database on every exit path.

The backend profile covers all four workspace roles across two 51-run workspaces. It
checks hidden and mixed IDs, quarantine, upload and worker retry ownership, and mappings.
It also checks samples and assays, curation and reversal, saving analysis outputs, audit
scope and hash versions, facets, totals, comparison, and refusal of global mutations.
The frontend profile covers workspace cache/state/URL clearing, request
ownership and cancellation, late-response rejection, later-page comparison,
and the 12-run comparison cap.

Audit hash verification must run with the database session in UTC: the version-2
hash format encodes timestamps in session time. Do not change the format of rows
that are already hashed.

`make acceptance` is a local command only; no workflow, schedule or required check
runs it.

## Inspect and Back Up the Development Database

Before a demo reset or destructive migration, confirm the target and take a
backup from the repository root:

```bash
make db-inventory
make db-backup
```

`db-inventory` is read-only. `db-backup` writes a custom-format dump beneath the
ignored `backend/backups/` directory and refuses to overwrite an existing file.
It invokes `pg_dump` against the exact host, port, database, and role in
`DATABASE_URL`; install a compatible PostgreSQL client on the host first.
Preserve the printed backup path in the operator notes.

## Seed Identities and the Metric Catalog

The development Docker entrypoint migrates the schema, reconciles the stable
workspaces/personas, seeds the metric catalog, and then loads `DEV_DATA_PROFILE`.
The development Compose default is `demo` (sandbox plus company preview), also when
the variable is empty. Use `minimal` for the checked-in eight-run sandbox only, `scale`
for sandbox plus the generated
1,000-run company history, or `none` for identities/catalog only. All corpus
profiles require development workspace enforcement and an owner migration DSN.
To run the seed steps explicitly from `backend/`:

```bash
uv run alembic upgrade head
uv run python -m app.db.seeds.runner development --dry-run
uv run python -m app.db.seeds.runner development
uv run python -m app.db.seeds.runner metrics --dry-run
uv run python -m app.db.seeds.runner metrics
```

Development seeding is idempotent and rejects stable-ID or natural-key drift.
The corpus loader never creates or promotes global metrics, so metric seeding or
other platform-admin catalog preparation must finish before bootstrap.

## Reset and Rebuild Both Demo Workspaces

All commands in this section require `ENV=development`. The demo CLI accepts only the
two stable workspace identities from the seed data. It requires active workspaces and
restricts each of the sandbox and company profiles to its intended workspace.

First inspect the exact deletion inventory:

```bash
uv run python -m scripts.synth_data.demo_data reset \
  --workspace development-sandbox \
  --dry-run
uv run python -m scripts.synth_data.demo_data reset \
  --workspace fictional-company-history \
  --dry-run
```

Then reset only the intended workspace with its exact typed confirmation:

```bash
uv run python -m scripts.synth_data.demo_data reset \
  --workspace development-sandbox \
  --confirm "RESET development-sandbox"
uv run python -m scripts.synth_data.demo_data reset \
  --workspace fictional-company-history \
  --confirm "RESET fictional-company-history"
```

Reset preserves workspace IDs, personas, memberships, roles, and audit rows. It
removes workspace-owned corpus content, corpus load records, retained files, and
recognized orphan directories.

Validate each checked-in profile before writing, then load it:

```bash
uv run python -m scripts.synth_data.demo_data bootstrap \
  --profile sandbox \
  --workspace development-sandbox \
  --actor local-demo-operator \
  --dry-run
uv run python -m scripts.synth_data.demo_data bootstrap \
  --profile sandbox \
  --workspace development-sandbox \
  --actor local-demo-operator

uv run python -m scripts.synth_data.demo_data bootstrap \
  --profile company-preview \
  --workspace fictional-company-history \
  --actor local-demo-operator \
  --dry-run
uv run python -m scripts.synth_data.demo_data bootstrap \
  --profile company-preview \
  --workspace fictional-company-history \
  --actor local-demo-operator
```

Use `--profile company-full` in the final two commands to generate/load the
1,000-run history. If the full artifacts are absent, the first `--dry-run` only checks
the policy for ignored output and reports that generation is required. It cannot
preflight files that do not exist.

The second `company-full` command, without `--dry-run`, generates files under the
ignored `backend/generated-data/company_history_1k/` root. It then runs the loader's
preflight before any database or durable retained-source writes. Once the artifacts exist, rerun
`company-full --dry-run` for a fully read-only artifact and metric preflight.
Preview and full share stable keys: preview then full ends at 1,000 runs, while
full then preview is an idempotent no-op.

### Expected Inventories

| Profile | Runs | Raw/normalized/curated measurements | Events | Phases |
| --- | ---: | ---: | ---: | ---: |
| Development Sandbox | 8 | 53,630 each | 32 | 24 |
| Company preview | 12 | 74,661 each | 48 | 36 |
| Company full | 1,000 | Loader-reported `expected_measurements` | Manifest total | Manifest total |

The Development Sandbox manifest counts 54,040 CSV readings. The reset inventory
counts 410 assay results and their 161 samples separately from time-series measurements.

For every successful load, require `failed=0`, confirm the printed corpus
fingerprint/generator revision, and compare the post-load reset `--dry-run`
inventory with the table above. For the full corpus, the load record's expected
measurement count and the loader output must equal the generated manifest's totals;
do not substitute an estimate.

## Switch Personas and Review the UI

Use disabled authentication in development to select a seeded persona:

```dotenv
ENV=development
AUTH_MODE=disabled
```

At [http://localhost:3100](http://localhost:3100), open the user menu:

- **Developer** should see only the eight Development Sandbox runs.
- **Company Scientist** should see only the selected 12- or 1,000-run Fictional
  Company History state.
- **Workspace Administrator** can switch between both active workspaces; select
  an explicit workspace before opening workspace-scoped routes.

Changing persona or workspace must return to a safe route, clear old filters and
selected IDs, and prevent old responses from rendering. `Legacy Quarantine`
must never appear in list totals, facets, search, direct routes, or comparison.

For local API diagnosis, `X-Dev-Persona` selects a seeded persona and
`X-Workspace-ID` selects one of that persona's memberships. These headers are
development-only test aids, not production authentication.

## Inspect Quarantine

Quarantine is deliberately unavailable through ordinary APIs, even to the
seeded platform administrator. Inspect it only through a read-only operator
session. With the default Docker database:

```bash
docker exec fermplot-db psql -U fermplot -d fermplot -c \
  "SELECT w.slug, count(r.id) AS runs
   FROM workspaces w
   LEFT JOIN runs r ON r.workspace_id = w.id
   WHERE w.status = 'quarantined'
   GROUP BY w.slug;"
```

Adjust the database name if `db-inventory` reports a different development
target. Do not add a quarantine membership or repair legacy rows by guessing
from names; either leave them quarantined or perform a separately reviewed,
explicit reassignment.

## Resume Loads and Recover Orphan Files

If bootstrap stops, rerun the same profile, workspace, actor label, and manifest.
The loader uses its records to resume failed or incomplete entries, adopt matching stable keys, and
skips completed entries. Never edit artifact bytes beneath an existing stable
key: a changed entry or corpus fingerprint must fail closed.

Retained-source directories contain `.fermplot-source.json`. A reset removes a
directory only when the marker's workspace ID and data-source ID match the
directory name. If reset reports a cleanup error:

1. Keep the error and dry-run inventory in the operator notes.
2. Inspect the marker and filesystem permissions without renaming or forging it.
3. Correct the external filesystem problem.
4. Rerun the same confirmed reset.

The orphan scan still recognizes the workspace marker after the reset removes its database row.

Do not recursively delete the whole upload root; other workspaces may own
adjacent directories.

## Baseline Rebuild, Not Downgrade

Alembic cannot downgrade the frozen baseline. Migrate a local database behind head
with `uv run alembic upgrade head`. Alembic refuses a database whose revision the
checkout does not know. To start over, inventory or back up any state worth keeping.
Then use the guarded `make dev-db-rebuild` to recreate and reload the explicit local
development target. Never use it against a shared or irreplaceable database.

## Full-Corpus Manual Gate

After `make acceptance` passes and the full company profile loads:

1. verify the exact inventories and workspace/persona visibility above;
2. run visual QA as documented in
   [`company-scale-synthetic-data.md`](company-scale-synthetic-data.md);
3. inspect discovery, filtering, comparison, charts, samples/assays, and
   representative anomalies at `localhost:3100`; and
4. file any defect found as its own GitHub issue.

This 1,000-run review is a manual step and is not part of `make acceptance`.
