# Bootstrapping an empty database

A fresh database migrates from empty to head in the backend entrypoint, which also seeds
the metric catalogue, so [metric-catalog.md](metric-catalog.md) does not apply. Experiments and Results need the steps
below after the administrator and `alpha-studies` workspace exist ([deploy-production.md](deploy-production.md) (e)). Every command
runs from the deploy directory on the box:

```bash
fp() { docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml "$@"; }
```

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

The commands need the owner DSN; if the container's `DATABASE_URL` is the restricted
application role, pass `-e DATABASE_URL="$MIGRATION_DATABASE_URL"` to `exec`.

## 2. Retained storage

With responses enabled, every upload and every corpus load refuses with
`retained_capacity_unconfigured` until a capacity plan is applied for the workspace.
Apply the first plan for `alpha-studies`: it creates the deployment capacity row. Every
workspace approved after that gets `RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES=8589934592`
(8 GiB) automatically, with an audit row, and `DEMO_WORKSPACE_SLUG=alpha-studies` admits
each new account to the example studies as a viewer ([deploy-production.md](deploy-production.md) (m)). A workspace approved before the
capacity row existed has no budget; apply a plan for it the same way.

```bash
fp exec backend python -m app.db.retained_storage --workspace <WORKSPACE_UUID> --output /tmp/retained-measure
```

Fill `minimum_free_bytes`, `retained_limit_bytes` and `rationale` in the generated plan
(`docs/ops/retained-storage.md`), then:

```bash
fp exec backend python -m app.db.retained_storage --workspace <WORKSPACE_UUID> \
  --apply /tmp/retained-plan.json --expected-digest <PLAN_DIGEST> \
  --actor "Sophie" --reason "Alpha prototype"
```

The floor can never be lowered once applied. Each response attempt reserves 2 GiB and
two run concurrently, so an allowance under about 5 GiB refuses the first recompute with
`storage_refused`. A 3 GiB floor and 8 GiB allowance worked on the local stack.

## 3. Pilot catalogue plan

Response previews and recomputes refuse with `pilot_plan_inactive` until a reviewed plan
is registered and activated (`docs/ops/pilot-catalogue.md`). A plan is bound to the
catalogue digest, so generate it against the deployed catalogue rather than reusing a
file written for another image.

```bash
fp exec backend python -m app.db.pilot_catalogue                       # snapshot and digest
docker cp pilot-plan.json "$(fp ps -q backend)":/tmp/
fp exec backend python -m app.db.pilot_catalogue --plan /tmp/pilot-plan.json --register --activate --actor "Sophie"
```

Rate-type responses also need #850. A workspace admin can release withheld pH and OD600
observations only after the plan approves them as dimensionless
(`docs/ops/pilot-catalogue.md`, "Approving pH and OD600 as unitless").

Any later image whose metric catalogue differs stales the registration and withholds
every series ingested under the old catalogue (#858). After such a deploy: regenerate,
register and activate the plan, then run the repair in `docs/ops/scientific-readiness.md`.

## 4. Corpus

Generate on the Mac from the same commit as the deployed image:

```bash
cd backend
uv run python -m scripts.synth_data.generate --campaign alpha_studies --out generated-data/alpha_studies
rsync -av generated-data/alpha_studies/ fermplot-alpha:/srv/fermplot/corpus/alpha_studies/
```

Load inside the backend container, dry run first, detached because it takes hours
(180 runs took about three hours on the Mac; CHO runs are the slow ones):

```bash
fp exec -T backend python -m app.db.load_demo_corpus --manifest /corpus/alpha_studies/manifest.jsonl \
  --workspace alpha-studies --actor "Sophie" --dry-run
nohup docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  exec -T backend python -m app.db.load_demo_corpus --manifest /corpus/alpha_studies/manifest.jsonl \
  --workspace alpha-studies --actor "Sophie" > ~/load-alpha-studies.log 2>&1 &
```

Watch `df -h /srv/fermplot` during the load.

To reload a regenerated corpus into a workspace that already holds an older one, add
`--replace` to both commands (dry run first). It archives the old workspace as
`alpha-studies-retired-<YYYYMMDD>` and loads into a fresh `alpha-studies` that takes over the
name and members (`docs/company-scale-synthetic-data.md`, "Replacing a loaded corpus"). Then
run step 5 with a new journal file.

## 5. Studies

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
After the last study, `--apply` checks that every declared study exists with all its runs
bound and fails otherwise. Repeat with `--verify` in place of `--output` to run that check
alone.
The adapter's user agent is `fermplot-alpha-study-adapter/1`. If Cloudflare challenges
it, add a WAF skip rule for the operator address or run the adapter on the box against
`http://127.0.0.1:8080` with a matching `ALLOWED_ORIGINS` entry.

The local run produced nine studies and 370 response cells, none unresolved.

## 6. Acceptance

- Sign in; the workspace picker shows Example experiments.
- A run from each organism family draws its chart panels; the Data tab shows no
  `unit evidence unreviewed` notice.
- Compare three runs; event bands draw (#856).
- A designed study opens; the Results table, summary plot and design matrix fill.
- Run header → Export bundle downloads.
- Upload one small CSV and open the resulting run.
