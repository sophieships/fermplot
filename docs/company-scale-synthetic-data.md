# Company-Scale Synthetic Data

The company-history synthetic corpus extends the v0.2 fixture generator into a
larger demo and stress-test data source. It is generated on demand so the full
1,000-run corpus does not live in git. A 12-run preview is committed under
`backend/sample-data/v3/company_history_preview/`.

## Generate

From `backend/`:

```bash
uv run python -m scripts.synth_data.generate --campaign company_history_preview --out sample-data/v3/company_history_preview
uv run python -m scripts.synth_data.demo_data bootstrap \
  --profile company-full \
  --workspace <workspace-slug> \
  --actor <operator-label>
```

Each run emits an upload-compatible multi-frequency CSV and a `.truth.json`
sidecar. Campaign generation also writes `manifest.jsonl`, one row per run, with
the fictional program, site, scale, organism, product, phase anchors, event
anchors, demo tags, and relative artifact paths.

## Coverage

Across the full 1,000-run corpus, the generated company history spans 12 fictional
programs, 5 sites, 4 scale bands, and 24 months of synthetic run starts. It includes
E. coli recombinant processes, CHO fed-batch mAb processes, Komagataella/Pichia
methanol induction processes, Saccharomyces ethanol/bioproduct runs, Bacillus
secreted-protein runs, and Penicillium penicillin-inspired long batches. The committed
12-run preview exercises all six organism models but only the first site and 2 L scale.

Default run mix:

- 65% normal/golden-batch candidates
- 20% process-development variation
- 10% underperforming process batches
- 5% sensor or process pathologies

The company-full bootstrap owns the output location
`backend/generated-data/company_history_1k/` and refuses generation unless git confirms that
location is ignored. This prevents a caller from accidentally writing the large corpus into a
tracked path.

## Local Demo Load

With a local database configured and the global metric catalog already seeded, validate or load a
fixed profile through the ingestion pipeline:

```bash
uv run python -m scripts.synth_data.demo_data bootstrap \
  --profile company-preview \
  --workspace <workspace-slug> \
  --actor <operator-label> \
  --dry-run

uv run python -m scripts.synth_data.demo_data bootstrap \
  --profile company-preview \
  --workspace <workspace-slug> \
  --actor <operator-label>
```

Profiles are `sandbox` (the exact eight curated development fixtures), `company-preview` (the
checked-in 12-run company sample), and `company-full` (the generated 1,000-run history). Loading
preview and then full adopts the first 12 stable run keys and ends with 1,000 runs, not 1,012.

The loader never seeds metric definitions. It validates the target and artifacts, records a
workspace-owned resumable ledger, creates runs/data sources, retains source CSV/truth files in the
upload layout, ingests measurements, and materializes synthetic events, phases, samples, and assay
results. Re-running the same corpus is idempotent; changed bytes under a stable key are rejected.

For the complete guarded acceptance, reset/rebuild, persona-review, inventory, orphan-recovery, and
baseline-rebuild procedure, use [`workspace-demo-runbook.md`](workspace-demo-runbook.md).

## Retrospective alpha studies

The alpha demonstration uses 72 existing company-history runs: six per fictional program,
selected deterministically for site, working-volume and simulation-profile coverage. The subset
copies the original CSV and truth bytes, verifies their checksums, retains the original run keys,
and gives the smaller manifest its own corpus identity. It does not simulate new observations.

From a configured backend environment, create an operator-owned output directory outside git:

```bash
python -m scripts.synth_data.select_demo_corpus \
  --manifest generated-data/company_history_1k/manifest.jsonl \
  --out /private/operator/company_history_alpha_72
```

Load that manifest with the existing `app.db.load_demo_corpus` command, first using `--dry-run`.
The study adapter then works through authenticated HTTP commands in the existing owning workspace.
It groups seven unhomed v2 fixtures into two studies and the subset into twelve program studies.
It preserves run IDs, measurements, existing homes and the `M1 prototype glucose study` definitions. New design units
are explicitly retrospective synthetic process executions; replication remains unspecified and
source metadata becomes recorded conditions, not invented planned operating conditions.

```bash
python -m app.db.adapt_demo_studies \
  --base-url https://alpha.fermplot.com \
  --credentials /private/operator/admin-login.json \
  --workspace development-sandbox \
  --manifest /private/operator/company_history_alpha_72/manifest.jsonl \
  --responses /private/operator/alpha-response-definitions.json \
  --output /private/operator/study-plan.json
```

The credentials file contains `email` and `password`. The response file maps `default` and optional
company `model_key` values to lists of validated response definitions. These must use actual metric
and unit IDs covered by the deployment's reviewed, active pilot plan. Specify one observation source
per response. For CSV synthetic assays, select the original Measurement rows with
`source_kind: measurements` and omit the assay-method filter. Retained computations withhold the
duplicate AssayResult projections of those CSV observations; do not count both representations.
Do not infer a conversion from a label.

Review the emitted plan, then repeat with `--apply --journal /private/operator/study-journal.json`.
Keep that same journal for every restart: it retains each exact command body, idempotency key,
original If-Match and receipt before the next command runs. The adapter refuses a different plan,
principal, deployment, foreign run home, or an existing target study without its journal.
It saves representative preview evidence before authoring responses, refreshes access before each
bounded recompute batch, and awaits terminal jobs before logging out. A timeout leaves the session
unrevoked for the remaining jobs and requires operator inspection. A failed job remains a failure;
the adapter does not rewrite observations or scientific eligibility rules to fill a cell.

Sequential fast previews can hit the preparation concurrency limit while released previews await
the 10-second admission TTL ([#745](https://github.com/sophieships/fermplot-redesign/issues/745)). If confirmed,
wait for expiry and resume with the exact same journal; do not alter admission limits or state.

After the new studies, it recomputes the four existing runs in `M1 prototype glucose study` against their three retained response
definitions so an expanded pilot plan does not leave their cells stale. Run adaptation after the
final deployment/migrations, then inspect matrix freshness and result reasons. Keep credentials,
generated files, plans, preview evidence and journals out of commits.

## Production Load

The loading half of this toolchain ships in the backend image; the generating half does not.
`backend/scripts/` is excluded by `backend/.dockerignore`, so `app/db/corpus/` holds the loader,
the manifest models, the fingerprint helpers, the workspace resolver, and the workspace corpus
lock, and `scripts.synth_data.*` re-exports them for local dev tooling. Generation, simulation,
campaign recipes, and visual QA stay under `backend/scripts/`.

On a deployment the corpus is therefore *generated on the operator's machine and copied to the
host*, where `docker-compose.prod.yml` bind-mounts it read-only at `/corpus`. One command on the
operator's machine does all three parts — generate, copy, load:

```bash
cd backend
uv run python -m app.db.seed_demo_corpus --profile company-full
```

`--profile qa` (the default) is unchanged: it uploads the ten curated v2 CSVs over HTTPS.

The container-side half is its own operator command; use it to resume, or to load a corpus that
is already on the host:

```bash
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  exec -T backend python -m app.db.load_demo_corpus \
  --manifest /corpus/company_history_1k/manifest.jsonl \
  --workspace demo-lab --actor <operator-label>
```

Unlike `scripts.synth_data.demo_data`, it has no `ENV=development` guard and no development-persona
restriction: it targets any **active** workspace by slug or UUID, and refuses an archived or
quarantined one. It prints an inventory of the corpus, the workspace, and the ledger state before
it writes anything, then a progress line every `--progress-every` runs. `--dry-run` validates the
manifest, every artifact checksum, and the metric catalog without writing; `--limit N` loads a
prefix. Exit codes are `0` loaded, `1` some runs failed with a resumable ledger, `2` refused
before starting.

Two prerequisites it enforces rather than assumes:

- the target workspace exists and is active (`app.db.ensure_demo_workspace`);
- the global metric catalog is seeded (`python -m app.db.seeds.runner metrics`) — the container
  entrypoint does this on every start now, but the loader still checks, because it will not write
  measurements it cannot resolve.

Measured cost, M-series Mac against local PostgreSQL: generation of the 1,000-run corpus takes
~3 min and ~70 MB on disk; the load takes ~10.9 s per run at a flat rate (~3 h for 1,000, after
~2 min of up-front checksum and manifest validation) and grows PostgreSQL by ~10.6 MB per run —
~10-11 GB for the full corpus. Size the target volume before loading it, or load a prefix with `--limit`.
Deployment steps, disk checks, and the resume procedure are in
[`ops/deploy-production.md`](ops/deploy-production.md) section (o).

To inspect or reset only workspace content while preserving the workspace, personas, memberships,
roles, and audit rows:

```bash
uv run python -m scripts.synth_data.demo_data reset \
  --workspace <workspace-slug> \
  --dry-run

uv run python -m scripts.synth_data.demo_data reset \
  --workspace <workspace-slug> \
  --confirm "RESET <workspace-slug>"
```

## Visual QA

Generate normalized process-family plots and a JSON sanity report from any corpus
manifest:

```bash
uv run python -m scripts.synth_data.visual_qa \
  --manifest sample-data/v3/company_history_preview/manifest.jsonl \
  --out generated-data/visual_qa \
  --strict
```

The SVG normalizes time and value within each process family so a bioprocess
engineer can judge trajectory shape, phase transitions, substrate/byproduct
behavior, and product accumulation without ethanol or penicillin runs dominating
the shared scale. The strict report fails on negative physical metrics, decreasing
cumulative feeds, and missing family-specific signatures.

## Research Anchors

The simulators are simple models that reproduce signatures from published bioprocess
examples: E. coli acetate/overflow behavior,
CHO lactate switching and ammonia stress, Pichia glycerol-to-methanol induction,
yeast ethanol/glycerol fed-batch ranges, and IndPenSim-style golden-batch
deviation analysis.
