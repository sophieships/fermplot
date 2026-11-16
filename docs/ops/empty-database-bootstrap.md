# Bootstrapping an empty database

The order below rebuilds a deployment from an empty database. Each step gives its wall
time from the rehearsal on 2026-11-16 (UTC): the runner host at `99b8f42f1` (PR #2128), with the
stack pinned to two cores. That box is amd64, and alpha is a t4g.medium (arm64, 2 vCPU,
3.8 GB), so expect alpha to be the same or slower. From an empty database to verified
studies, the commands took 52 minutes, 41 of them the corpus load; generating the corpus
(step 5) can happen beforehand. Every command runs from the deploy directory on the box:

```bash
fp() { docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml "$@"; }
```

## 0. Schema, administrator and demo account

On an empty database, `./scripts/ops/deploy.sh` finds no Alembic revision, stops the
writers and migrates once from empty in a one-off container. The backend entrypoint then
seeds the metric catalogue, so [metric-catalog.md](metric-catalog.md) does not apply.
Rehearsal: 84 revisions and the stack up in 41 s, database 15 MB.

Then the administrator and the demo account ([deploy-production.md](deploy-production.md) (e)):
`bootstrap_admin --workspace-slug alpha-studies --workspace-name "Example experiments"`,
then `ensure_demo_user`. About 2 s each.

## 1. Canonical units

The metric seed does not set canonical units; without them the pilot plan in step 3
does not validate. `scp` `docs/ops/canonical-unit-plan-20260905.json` and
`docs/ops/canonical-unit-plan-20261027.json` to the box, then preview and apply each, in
that order:

```bash
for plan in canonical-unit-plan-20260905.json canonical-unit-plan-20261027.json; do
  docker cp "$plan" "$(fp ps -q backend)":/tmp/
  fp exec backend python -m app.db.adopt_canonical_units --plan "/tmp/$plan" --actor "Sophie"
  fp exec backend python -m app.db.adopt_canonical_units --plan "/tmp/$plan" --actor "Sophie" --apply
done
```

The command connects with the container's `MIGRATION_DATABASE_URL`. Rehearsal: about 2 s
per command; 45 of the 46 metrics then have a canonical unit (`foam_proxy` has none).

## 2. Retained storage

With responses enabled, every upload and every corpus load refuses with
`retained_capacity_unconfigured` until the deployment's capacity row exists, and response
work in a workspace refuses the same way until that workspace has a budget. The first
plan, for `alpha-studies`, creates the capacity row and the workspace's budget. A
workspace approved through an access request after that gets
`RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES=8589934592` (8 GiB) automatically, with an
audit row, and `DEMO_WORKSPACE_SLUG=alpha-studies` admits each new account to the example
studies as a viewer ([deploy-production.md](deploy-production.md) (m)). A workspace made
any other way, such as Demo Lab in step 4, has no budget; apply a plan for it the same way.

```bash
fp exec backend python -m app.db.retained_storage --workspace <WORKSPACE_UUID> --output /tmp/retained-measure
```

Fill `minimum_free_bytes`, `retained_limit_bytes` and `rationale` in
`/tmp/retained-measure/plan-template.json` (`docs/ops/retained-storage.md`) and save it as
`/tmp/retained-plan.json`. The expected digest is the digest of the parsed plan, not the
file's sha256 (`docs/ops/retained-storage.md`, "Apply"):

```bash
fp exec -T backend python -c 'from pathlib import Path; from app.services.retained_storage_operations import RetainedStoragePlan, document_digest; print(document_digest(RetainedStoragePlan.model_validate_json(Path("/tmp/retained-plan.json").read_text())))'
fp exec backend python -m app.db.retained_storage --workspace <WORKSPACE_UUID> \
  --apply /tmp/retained-plan.json --expected-digest <PLAN_DIGEST> \
  --actor "Sophie" --reason "Alpha prototype"
```

The floor can never be lowered once applied. Each response attempt reserves 2 GiB and
two run concurrently, so an allowance under about 5 GiB refuses the first recompute with
`storage_refused`. The rehearsal used a 3 GiB floor and an 8 GiB allowance; each command
took under 2 s.

## 3. Pilot catalogue plan and rate results

Response previews and recomputes refuse with `pilot_plan_inactive` until a reviewed plan
is registered and activated (`docs/ops/pilot-catalogue.md`). A plan is bound to the
catalogue digest, so generate it against the deployed catalogue rather than reusing a
file written for another image.

```bash
fp exec backend python -m app.db.pilot_catalogue                       # snapshot and digest
docker cp pilot-plan.json "$(fp ps -q backend)":/tmp/
fp exec backend python -m app.db.pilot_catalogue --plan /tmp/pilot-plan.json             # validate
fp exec backend python -m app.db.pilot_catalogue --plan /tmp/pilot-plan.json --register --activate --actor "Sophie"
fp exec backend python -m app.db.rate_activation --actor "Sophie" --reviewer "Sophie"    # preview
fp exec backend python -m app.db.rate_activation --actor "Sophie" --reviewer "Sophie" --apply
```

The rehearsal's plan approved the 45 metrics that have a canonical unit, by the rules in
`docs/ops/pilot-catalogue.md`, with pH and OD600 at `absent_unit: adopt_canonical`. Each
command took about 2 s.

Any later image whose metric catalogue differs stales the registration and withholds
every series ingested under the old catalogue (#858). After such a deploy: regenerate,
register and activate the plan, run `rate_activation` again, then run the repair in
`docs/ops/scientific-readiness.md`.

## 4. Demo Lab

The QA corpus goes in its own workspace. Create it in the container, give it a retained
plan (step 2), then seed it from the Mac against the public URL:

```bash
fp exec backend python -m app.db.ensure_demo_workspace --email sophie@fermplot.com --workspace-slug demo-lab
```

```bash
cd backend
DATABASE_URL='postgresql+psycopg://unused:unused@127.0.0.1:1/unused' DEMO_SEED_EMAIL=sophie@fermplot.com \
  uv run python -m app.db.seed_demo_corpus --skip-workspace --workspace-slug demo-lab
```

Pass `--workspace-slug demo-lab` to both: both commands otherwise take
`DEMO_WORKSPACE_SLUG`, which is `alpha-studies`. The seeder prompts for the
administrator password and, like the study adapter in step 6, never connects to the
placeholder database. Rehearsal: ten runs in 124 s.

## 5. Corpus

Generate on the Mac from the same commit as the deployed image:

```bash
cd backend
uv run python -m scripts.synth_data.generate --campaign alpha_studies --out generated-data/alpha_studies
rsync -av generated-data/alpha_studies/ fermplot-alpha:/srv/fermplot/corpus/alpha_studies/
```

Rehearsal: 450 s on four cores for 180 runs and 13 MB, generator revision
`v4-mechanistic-6`.

Load inside the backend container, dry run first, detached:

```bash
fp exec -T backend python -m app.db.load_demo_corpus --manifest /corpus/alpha_studies/manifest.jsonl \
  --workspace alpha-studies --actor "Sophie" --dry-run
nohup docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  exec -T backend python -m app.db.load_demo_corpus --manifest /corpus/alpha_studies/manifest.jsonl \
  --workspace alpha-studies --actor "Sophie" > ~/load-alpha-studies.log 2>&1 &
```

Rehearsal: the dry run took 9 s and counted 1,582,755 measurements. The load created
180 runs with none failed in 41 min (2,440 s), and the database grew by about 115 MB a
minute to 4.8 GB. Watch `df -h /srv/fermplot` during the load.

To reload a regenerated corpus into a workspace that already holds an older one, add
`--replace` to both commands (dry run first). It archives the old workspace as
`alpha-studies-retired-<YYYYMMDD>` and loads into a fresh `alpha-studies` that takes over the
name and members (`docs/company-scale-synthetic-data.md`, "Replacing a loaded corpus"). Then
run step 6 with a new journal file.

## 6. Studies

From the Mac, against the public URL, with a credentials file holding the administrator
login (mode 600, outside the repository):

```bash
cd backend
DATABASE_URL='postgresql+psycopg://unused:unused@127.0.0.1:1/unused' \
  uv run python -m app.db.adapt_demo_studies --base-url https://alpha.fermplot.com \
  --credentials /private/operator/alpha-login.json --workspace alpha-studies \
  --studies generated-data/alpha_studies/studies.json --output /private/operator/alpha-study-plan.json
```

The adapter talks only HTTP, but it imports a module that refuses to load without
`DATABASE_URL`, so the placeholder above is enough and is never connected to.

Review the plan, then repeat with `--apply --journal /private/operator/alpha-study-journal.json`.
Before the first study, `--apply` declares run-zero clock alignment on every elapsed-time
source of every corpus run in `manifest.jsonl` beside `studies.json`, in a study or not,
that has none, and `--verify` fails while one is unaligned.
After the last study, `--apply` checks that every declared study exists with all its runs
bound and fails otherwise. Repeat with `--verify` in place of `--output` to run that check
alone.
The adapter's user agent is `fermplot-alpha-study-adapter/1`. If Cloudflare challenges
it, add a WAF skip rule for the operator address or run the adapter on the box against
`http://127.0.0.1:8080` with a matching `ALLOWED_ORIGINS` entry.

Rehearsal: the plan took 8 s and `--apply` 413 s. It made nine studies, bound 124 runs to
125 design units (`bacillus-medium-ph` declares one unit without a run) and ran 370
response jobs, all of which succeeded. `--verify` took 2 s.

## 7. Demo artifacts and boards

From the Mac, with the same credentials file and placeholder `DATABASE_URL` as step 6:

```bash
cd backend
DATABASE_URL='postgresql+psycopg://unused:unused@127.0.0.1:1/unused' \
  uv run python -m app.db.author_demo_boards --base-url https://alpha.fermplot.com \
  --credentials /private/operator/alpha-login.json --workspace alpha-studies
```

It plans from the workspace's live studies and prints the plan. Review it, then repeat
with `--apply --journal /private/operator/alpha-board-journal.json`. `--apply` creates the
lead overlay first, because the demo opens the workspace's oldest `timeseries:v1`
artifact, and refuses while an older one exists. It ends with the check `--verify` runs
alone: every planned artifact has rendered evidence, every board has its items and the
oldest `timeseries:v1` artifact is the lead overlay.

## 8. Checks and acceptance

Run the invariant probes read-only, from the repo root on the Mac:

```bash
ssh fermplot-alpha "docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' fermplot-db \
  psql -U fermplot -d fermplot -v ON_ERROR_STOP=1" < scripts/ops/invariant-probes.sql
```

Every count must be 0 except AU7, which counts gaps in the audit id sequence: a
rolled-back insert leaves one, so a gap is not by itself a removed row. Rehearsal: 25 s,
AU7 = 5, every other probe 0. The active pilot registration's `catalogue_epoch` must
equal `scientific_catalog_epoch.revision`; otherwise every screen withholds observations as
`metric catalogue changed`.

- Sign in; the workspace picker shows Example experiments and Demo Lab.
- A run from each organism family draws its chart panels; the Data tab shows no
  `unit evidence unreviewed` notice.
- Compare three runs; event bands draw (#856).
- A designed study opens; the Results table, summary plot and design matrix fill.
- Run header → Export bundle downloads.
- Upload one small CSV and open the resulting run.
- `/demo` signs in as the demo account and lands in Example experiments.

Rehearsal shape afterwards: three workspaces (`alpha-studies`, `demo-lab` and the
migrations' `legacy-quarantine`), two users, 190 runs, 1,602,956 measurements, 22,745
assay results, 4,240 samples, 28,809 audit rows. The database was 4.9 GB:
`measurements` 1.95 GB, `measurements_normalized` 1.87 GB, `measurements_raw` 0.94 GB,
`assay_results` 28 MB, `audit_logs` 23 MB. Retained files took 40 MB.
