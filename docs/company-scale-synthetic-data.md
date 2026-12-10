# Company-Scale Synthetic Data

The company-history synthetic corpus extends the v0.2 fixture generator into a
larger demo and stress-test data source. The generator makes the full 1,000-run corpus
on demand, so it stays out of git. Git tracks the 12-run preview under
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
sidecar. The generator also writes one row per run to `manifest.jsonl`. Each row
names the fictional program, site, scale, organism, and product. It also records
phase anchors, event anchors, demo tags, and relative artifact paths.

## Coverage

The full 1,000-run company history covers 12 fictional programs, 5 sites, and 4 scale
bands. Synthetic run starts span 24 months. The corpus includes
E. coli recombinant processes, CHO fed-batch mAb processes, and Komagataella/Pichia
methanol induction processes. It also includes Saccharomyces ethanol/bioproduct runs,
Bacillus secreted-protein runs, and Penicillium penicillin-inspired long batches. The committed
12-run preview exercises all six organism models but only the first site and 2 L scale.

Default run mix:

- 65% normal/golden-batch candidates
- 20% process-development variation
- 10% underperforming process batches
- 5% sensor or process pathologies

The company-full bootstrap owns the output location
`backend/generated-data/company_history_1k/`. It generates the corpus only if git
confirms that it ignores that location. This prevents a caller from accidentally
writing the large corpus into a tracked path.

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

The loader never seeds metric definitions. It validates the target and artifacts, then
saves a resumable load record. The workspace owns the load record.
The loader creates runs and sources, retains source CSV and truth files in the upload
layout, and ingests observations.

Each run declares [working volume](contracts/reactor-balance.md#working-volume-sources) on the simulated
`Vessel Volume (L)` channel. Development preview refresh can replace that declaration.
A declaration that a person changes blocks refresh. The loader places the manifest's
events and phases on the run clock. Each run has typed `inoculation` and `final_harvest`
events and a timed production anchor.

E. coli and Pichia use `induction` as the anchor. CHO uses `temperature_shift`.
Bacillus, Penicillium, and yeast ethanol use `production_start`. Yeast ethanol uses
feed start for both its production anchor and production phase boundary.

The loader writes each run's assay columns to a long CSV beside the corpus CSV. It
ingests the file through the product's assay path as the run's second source, of type
`assay`. The samples and results belong to assay acquisitions. Each generation writes
one audit row. The time-series source retains the original CSV and records the
transferred assay columns in its interpretation options. Ingestion and reprocessing
skip those columns.

An assay column without a usable unit, such as Foam Proxy, stays in the time-series source.

Runs and both source interpretations use the site timezone. Redwood City uses
`America/Los_Angeles`, Durham uses `America/New_York`, Basel uses `Europe/Zurich`, Singapore uses
`Asia/Singapore`, and Cork uses `Europe/Dublin`. The loader's `--timezone` supplies the zone for
entries outside those sites.

The loader adopts a run from before separate assay uploads with a warning. The run keeps
its assays where the older loader wrote them. Replacing the corpus reloads the assays.
Running the same corpus again is idempotent. The loader adopts an existing run under a
stable key only if its entry matches the one that loaded it. It checks for the same
artifact bytes, events, phases, `run_start_day`, and every other run field.

Only corpus-level fields may differ. These are corpus name, campaign, fingerprints, run
and measurement counts, generator revision, and artifact paths. Any other difference
fails that entry with `changed <fields> under corpus key <key>`. The load record stays
incomplete.

The loader holds the workspace's session-scoped advisory lock for the whole load. If
it finds a load record still `running`, the previous loader's connection is gone.
This happens after a crash or an earlier `--limit` load. The new loader takes over the
record and warns that it did so. Each attempt at an entry starts clean. A failed
attempt keeps no disposition, run, or completion time from an earlier attempt.

For the complete guarded acceptance, reset/rebuild, persona-review, inventory, orphan-recovery, and
baseline-rebuild procedure, use [`workspace-demo-runbook.md`](workspace-demo-runbook.md).

## Designed alpha experiments

The alpha demonstration corpus is the generated `alpha_studies` campaign. It has about
180 runs covering nine designed experiments plus eight unassigned history runs per program.
The experiments draw their reference runs from that history.

- E. coli induction DoE in two blocks
- CHO feed-strategy DoE
- Pichia methanol setpoint optimization
- Yeast clone comparison
- Bacillus medium × pH factorial with a control and a never-executed blank
- E. coli scale-up ladder
- Completed 24-batch CHO manufacturing campaign
- Penicillin golden-batch characterization
- The unchanged seven sensor-pathology fixtures

The definitions live in
`backend/scripts/synth_data/studies/definitions.py`; `recipes.py` turns each executed unit into
a `CampaignRun` whose planned factor values reach the simulator through the `RunRecipe`
planned-condition fields (`production_temperature_c`, `inducer_mm`, `feed_bolus_percent_per_day`,
`temperature_shift_h`, `methanol_setpoint_g_l`, `ph_setpoint`, `clone`, `medium`, `scale_l`).
Run names follow a site convention (`ECP101-DOE08-U07`). The generator fixes seeds per
experiment and planned unit. It spreads inoculations across weekdays to match each
experiment's schedule in practice. Block 2 of the E. coli DoE uses a second lot of the
current medium (`M1-L2`, about 5 % lower titer).

Each planned unit stores its block in `block_label`, separate from its factors.
The blocks confound any factor that copies them. The effects model refuses that factor.

Generate it into an ignored or operator-owned directory:

```bash
cd backend
uv run python -m scripts.synth_data.generate --campaign alpha_studies --out generated-data/alpha_studies
```

Besides `manifest.jsonl`, the generator writes a `studies.json` sidecar (schema in
`backend/app/db/corpus/studies.py`, version 1). It records each experiment's factors and
levels and every planned unit's role, replicate group, block, and notes. It includes
planned factor values. It reads the `recorded` factor values from each run's truth JSON
`recorded_conditions`. The blank and unexecuted units have null recorded values. The
sidecar also contains references, responses by metric code and unit symbol, and the target
lifecycle state.

A response event window names its catalog `event_kind`. The corpus loader ignores the
sidecar. Load the manifest with `app.db.load_demo_corpus` as usual, first with `--dry-run`.

Then author the experiments through the authenticated command API:

```bash
uv run python -m app.db.adapt_demo_studies \
  --base-url http://localhost:8100 \
  --credentials /private/operator/scientist-login.json \
  --workspace development-sandbox \
  --studies generated-data/alpha_studies/studies.json \
  --output /private/operator/study-plan.json
```

The dry run resolves every `corpus_run_key` to a loaded, completed run. It uses the run
list and each run's retained metadata. It resolves every `metric_code` to a metric ID
and every unit symbol to a unit ID. It refuses anything the deployment cannot resolve.
It writes the exact command bodies to `--output`.

Review that plan, then repeat with `--apply --journal /private/operator/study-journal.json`.
For each design, the adapter creates the experiment, puts the factors, and puts all
planned units, including the blank and unexecuted units. It binds the executed units to
their runs. The blank and unexecuted units bind no run. The adapter then puts the planned
and recorded factor values. The provenance of recorded values names the truth file and run key.

The adapter adds the references. It previews each response against a representative run
before authoring it. It recomputes every run × response pair and waits for the batch.
Finally, it moves the experiment to the sidecar's lifecycle state. If the sidecar calls
for completion, the adapter completes it with the stored conclusion. Binding runs already
makes a planned experiment active, so the adapter sends `start` only when needed.

The journal continues to use the same rules. The adapter keeps each command body,
idempotency key, original If-Match, and receipt before
running the next command. An interrupted invocation replays from the same journal. The
adapter refuses a different plan, principal, or deployment, or a run that already belongs
to another experiment. It also refuses an existing experiment of the same name without its
journal.

HTTP does not expose the pilot catalog plan. If the active plan excludes a response's
metric or unit, the preview fails with the server's reason before the adapter authors anything.

### Replacing a loaded corpus

A workspace holds one load record per corpus name. The loader refuses a manifest fingerprint
that differs from the recorded one with `already exists with a different fingerprint`.
The development bootstrap is the only exception. With `ENV=development`, it replaces the
Fictional Company History preview in place. It keeps the old preview if anything a person
made depends on the preview's runs. Elsewhere, load a regenerated corpus with `--replace`.

```bash
python -m app.db.load_demo_corpus --manifest /corpus/alpha_studies/manifest.jsonl \
  --workspace alpha-studies --replace --dry-run
```

The loader deletes nothing. Response recomputes leave retained scientific evidence.
Artifacts leave dependency rows that the database refuses to delete. The old corpus
therefore stays in the old workspace.

In one transaction, `--replace` renames the old workspace to `<slug>-retired-<YYYYMMDD>`,
appends `(retired YYYY-MM-DD)` to its name, and archives it. It creates an active
workspace with the original slug and name. It copies every active membership to the
new workspace and deactivates the old memberships. It grants the new workspace the
default retained allowance (`RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES`). The loader
then loads into the new workspace and resumes like any other load.

The dry run prints the retirement plan and the counts the old workspace keeps. It
writes nothing. When the load record already has the manifest's fingerprint,
`--replace` changes nothing and the load resumes in place.

Archiving hides a workspace's content from members. If the workspace holds runs no
corpus load created, boards, or artifacts, the replacement refuses and writes nothing.
`--retire-user-content` archives them with the rest. The loader also refuses a second
replacement of the same workspace on the same day. Run a replacement while nobody is
approving an access request. An approval that reads the old workspace before the
replacement commits admits the new account to the retired workspace.

After a replacement, author the experiments again with a new journal file: the new
workspace has none.

## Production Load

The backend image ships the loader but not the generator. `backend/.dockerignore` excludes
`backend/scripts/`, so `app/db/corpus/` holds the loader, manifest models, fingerprint helpers, workspace resolver, and workspace
corpus lock. `scripts.synth_data.*` re-exports them for local development tools.
Generation, simulation, campaign recipes, and visual QA stay under `backend/scripts/`.

For a deployment, the operator generates the corpus on their machine and copies it to
the host. On the host, `docker-compose.prod.yml` bind-mounts it read-only at `/corpus`.
One command on the operator's machine generates, copies, and loads the corpus in that order.

```bash
cd backend
uv run python -m app.db.seed_demo_corpus --profile company-full
```

`--profile qa` (the default) still uploads the ten curated v2 CSVs over HTTPS.

The container-side half is its own operator command; use it to resume, or to load a corpus that
is already on the host:

```bash
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  exec -T backend python -m app.db.load_demo_corpus \
  --manifest /corpus/company_history_1k/manifest.jsonl \
  --workspace demo-lab
```

`scripts.synth_data.demo_data` has an `ENV=development` guard and a development-persona
restriction. The container command has neither restriction. It targets any **active**
workspace by slug or UUID and refuses archived or quarantined workspaces. Before it writes
anything, it prints the corpus inventory, the workspace, and the state of the load record.
It then prints a progress line every `--progress-every` runs.

`--dry-run` validates the manifest, every artifact checksum, and the metric catalog
without writing. `--limit N` loads a prefix. The command exits `0` after loading, `1`
if some runs fail and the load record allows resumption, or `2` if it refuses before starting.

Two prerequisites it enforces rather than assumes:

- The target workspace exists and is active (`app.db.ensure_demo_workspace`).
- The metric catalog has seed data (`python -m app.db.seeds.runner metrics`). For gas
  declarations, `airflow_lpm` needs canonical `mol/h` and the inlet and outlet gas
  fractions need `%`. New catalogs seed those units. Apply the canonical unit plans
  to an existing catalog that still lacks them.
  [Canonical unit setup](ops/empty-database-bootstrap.md)

On an M-series Mac with local PostgreSQL, generation of the 1,000-run corpus took
~3 min and used ~70 MB on disk. Checksum and manifest validation took ~2 min up front.
The load then took ~10.9 s per run at a constant rate, or ~3 h for 1,000 runs.
It grew PostgreSQL by ~10.6 MB per run, or ~10-11 GB for the full corpus. Size the
target volume before loading it, or load a prefix with `--limit`.
Deployment steps, disk checks, and the resume procedure are in
[`ops/company-history-corpus.md`](ops/company-history-corpus.md).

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

The SVG normalizes time and value within each process family. A bioprocess engineer
can judge trajectory shape, phase transitions, substrate and byproduct behavior, and
product accumulation. The normalization keeps ethanol and penicillin runs from dominating
the shared scale.

The strict report fails on negative physical metrics, decreasing cumulative feeds, and
missing family-specific signatures. Examples include peak ethanol, methanol, protease,
viscosity, and VCD. It halves family minimums for `underperforming` runs. It reports a
negative reading in a `pathology` run as a warning because the truth file declares it
as an expected validation flag.

## Simulators

The simulator guide describes the reactor core and the six organism families.
[`synthetic-corpus-simulators.md`](synthetic-corpus-simulators.md).
