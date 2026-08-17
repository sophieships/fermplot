# Workspace Demo Data Runbook

This runbook rebuilds and validates the local Development Sandbox and Fictional
Company History workspaces. It keeps disposable acceptance resources separate
from the development database that holds user-facing demo data.

## Safety Boundaries

There are two independent database lanes:

- `TEST_DATABASE_URL` and `TEST_MIGRATION_DATABASE_URL` name one disposable
  database used only by `make acceptance`. Its name must match
  `^(test|fermplot_test)(_[a-z0-9]+)?$`.
- `DATABASE_URL` and `MIGRATION_DATABASE_URL` name the development database used
  by demo seed, bootstrap, reset, inventory, and backup commands.

Never point either test URL at the development or demo database. The acceptance
guard rejects protected names, mismatched application/owner targets, routing
aliases, and targets that match `DEVELOPMENT_DATABASE_URL` or
`DEMO_DATABASE_URL`. It replaces ambient runtime URLs in its child processes.

## Essential Local Acceptance

Start PostgreSQL, install Bun, and export explicit disposable URLs. The default
Docker development database is exposed on port 5532:

```bash
export TEST_DATABASE_URL='postgresql+psycopg://fermplot:fermplot@localhost:5532/fermplot_test'
export TEST_MIGRATION_DATABASE_URL="$TEST_DATABASE_URL"
make acceptance
```

The command:

1. validates the database identity before connecting;
2. creates runner-owned temporary upload storage;
3. runs the curated backend workspace/persona profile and controlled frontend
   workspace-switch tests;
4. compares every public table count, the Alembic revision, sequence values,
   and upload-directory contents with the freshly migrated baseline;
5. repeats the complete pass once; and
6. resets and migrates the disposable database on every exit path.

The backend profile covers all four workspace roles across two 51-run workspaces,
hidden and mixed IDs, quarantine, upload and worker retry ownership, mappings,
samples and assays, curation and reversal, analysis materialization, audit
scoping/hash versions, facets, totals, comparison, and global mutation denial.
The frontend profile covers workspace cache/state/URL clearing, request
ownership and cancellation, late-response rejection, later-page comparison,
and the 12-run comparison cap.

Audit hash verification must use the database session's canonical UTC timezone;
the version-2 format predates a timezone-independent timestamp encoding. Treat
this as a production-rollout migration requirement rather than changing the
format of already-hashed rows in place.

This is intentionally a local command. It is not part of a workflow, schedule,
matrix, nightly job, or required check.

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
The development Compose default is `minimal` (the checked-in eight-run sandbox).
Use `demo` for sandbox plus company preview, `scale` for sandbox plus the generated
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

All commands in this section require `ENV=development`. The demo CLI accepts
only the two stable seeded workspace identities, requires them to be active,
and fixes the sandbox and company profiles to their intended workspace.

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
removes workspace-owned corpus content, ledger rows, retained files, and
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
1,000-run history. When full artifacts are absent, its first `--dry-run`
validates only the ignored output policy and reports that generation would be
required; it cannot preflight files that do not exist. The following real
bootstrap generates beneath the ignored
`backend/generated-data/company_history_1k/` root and then performs loader
preflight before database or durable retained-source writes. Once the artifacts exist, rerun
`company-full --dry-run` for a fully read-only artifact and metric preflight.
Preview and full share stable keys: preview then full ends at 1,000 runs, while
full then preview is an idempotent no-op.

### Expected Inventories

| Profile | Runs | Raw/normalized/curated measurements | Events | Phases |
| --- | ---: | ---: | ---: | ---: |
| Development Sandbox | 8 | 52,667 each | 32 | 24 |
| Company preview | 12 | 74,661 each | 48 | 36 |
| Company full | 1,000 | Loader-reported `expected_measurements` | Manifest total | Manifest total |

For every successful load, require `failed=0`, confirm the printed corpus
fingerprint/generator revision, and compare the post-load reset `--dry-run`
inventory with the table above. For the full corpus, the ledger's expected
measurement count and the loader output are the generated manifest's exact
authority; do not substitute an estimate.

## Switch Personas and Review the UI

The local selector is available only when all of these are true:

```dotenv
ENV=development
AUTH_MODE=disabled
WORKSPACE_ENFORCEMENT_ENABLED=true
NEXT_PUBLIC_AUTH_MODE=disabled
NEXT_PUBLIC_WORKSPACE_ENFORCEMENT_ENABLED=true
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
The ledger resumes failed/incomplete entries, adopts matching stable keys, and
skips completed entries. Never edit artifact bytes beneath an existing stable
key: a changed entry or corpus fingerprint must fail closed.

Retained-source directories contain `.fermplot-source.json`. A reset removes a
directory only when the marker's workspace ID and data-source ID match the
directory name. If reset reports a cleanup error:

1. keep the error and dry-run inventory in the operator notes;
2. inspect the marker and filesystem permissions without renaming or forging it;
3. correct the external filesystem problem; and
4. rerun the same confirmed reset. The orphan scan still recognizes the
   workspace marker after its database row has been removed.

Do not recursively delete the whole upload root; other workspaces may own
adjacent directories.

## Downgrade Refusal and Destructive Mode

Workspace ownership downgrade is refused whenever any non-quarantine workspace
exists, even if it is empty. That is the expected safe result. For a disposable
pre-release database only, after inventory and backup, an operator may explicitly
acknowledge ownership loss:

```bash
FERMPLOT_ALLOW_WORKSPACE_OWNERSHIP_LOSS=1 \
FERMPLOT_WORKSPACE_DOWNGRADE_CONFIRM="DROP WORKSPACE OWNERSHIP" \
uv run alembic downgrade 0005_audit_target_type_assay
```

This removes the workspace ownership model and is not a demo reset. Never use it
to preserve or transform shared demo data. Prefer restoring a backup or creating
a fresh disposable database.

## Full-Corpus Manual Gate

After `make acceptance` passes and the full company profile loads:

1. verify the exact inventories and workspace/persona visibility above;
2. run visual QA as documented in
   [`company-scale-synthetic-data.md`](company-scale-synthetic-data.md);
3. inspect discovery, filtering, comparison, charts, samples/assays, and
   representative anomalies at `localhost:3100`; and
4. record the scientific/product review on GitHub issue #358, filing only valid
   follow-up defects.

This human 1,000-run review is intentionally separate from the lightweight local
acceptance command.
