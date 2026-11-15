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
Loads of one workspace hold its session-scoped advisory lock for the whole load, so a load that
finds the ledger still `running` was left by a loader whose connection is gone (a crash, or an
earlier `--limit` load); it takes the ledger over and says so in a warning. Each attempt at an
entry starts clean: a failed attempt keeps no disposition, run or completion time from an earlier
one.

For the complete guarded acceptance, reset/rebuild, persona-review, inventory, orphan-recovery, and
baseline-rebuild procedure, use [`workspace-demo-runbook.md`](workspace-demo-runbook.md).

## Designed alpha studies

The alpha demonstration corpus is the generated `alpha_studies` campaign: about 180 runs
covering nine designed studies (an E. coli induction DoE in two blocks, a CHO feed-strategy
DoE, a Pichia methanol-setpoint optimisation, a yeast clone comparison, a Bacillus medium × pH
factorial with a control and a never-executed blank, an E. coli scale-up ladder, a completed
24-batch CHO manufacturing campaign, a penicillin golden-batch characterisation and the
unchanged seven sensor-pathology fixtures), plus eight unassigned history runs per program that
the reference runs are borrowed from. The definitions live in
`backend/scripts/synth_data/studies/definitions.py`; `recipes.py` turns each executed unit into
a `CampaignRun` whose planned factor values reach the simulator through the `RunRecipe`
planned-condition fields (`production_temperature_c`, `inducer_mm`, `feed_bolus_percent_per_day`,
`temperature_shift_h`, `methanol_setpoint_g_l`, `ph_setpoint`, `clone`, `medium`, `scale_l`).
Run names follow a site convention (`ECP101-DOE08-U07`), seeds are fixed per study and unit,
and inoculations fall on weekdays spread the way each study would really run. Block 2 of the
E. coli DoE runs on a second lot of the current medium (`M1-L2`, about 5 % lower titer), which is
what the block factor recovers.

Generate it into an ignored or operator-owned directory:

```bash
cd backend
uv run python -m scripts.synth_data.generate --campaign alpha_studies --out generated-data/alpha_studies
```

Besides `manifest.jsonl`, the generator writes a `studies.json` sidecar (schema in
`backend/app/db/corpus/studies.py`, version 1). It carries every study's factors and levels,
all design units with roles, replicate groups, blocks and notes, the planned values, the
`recorded` values read back from each run's truth JSON `recorded_conditions` (null for the blank
and unexecuted units), references, responses by metric code and unit symbol, and the lifecycle
target. The corpus loader ignores the sidecar; load the manifest with `app.db.load_demo_corpus`
as usual, first with `--dry-run`.

Then author the studies through the authenticated command API:

```bash
uv run python -m app.db.adapt_demo_studies \
  --base-url http://localhost:8100 \
  --credentials /private/operator/scientist-login.json \
  --workspace development-sandbox \
  --studies generated-data/alpha_studies/studies.json \
  --output /private/operator/study-plan.json
```

The dry run resolves every `corpus_run_key` to a loaded, completed run (through the run list and
each run's retained metadata), every `metric_code` to a metric ID and every unit symbol to a unit
ID, refuses anything the deployment cannot resolve, and writes the exact command bodies to
`--output`. Review that plan, then repeat with `--apply --journal /private/operator/study-journal.json`.
Per study the adapter creates the experiment, puts the factors, puts all design units (including
the blank and unexecuted ones, which bind no run), binds the executed units to their runs,
puts planned and recorded conditions (recorded provenance names the truth file and run key),
adds the references, previews each response against a representative run before authoring it,
recomputes every run × response pair, awaits the batch, and finally moves the study to the
sidecar's lifecycle state — completing it with the stored conclusion where the sidecar says so.
Binding runs already makes a planned study active, so `start` is only sent when needed.

Journal semantics are unchanged: each command body, idempotency key, original If-Match and
receipt is retained before the next command runs, an interrupted invocation replays from the
same journal, and the adapter refuses a different plan, principal or deployment, a run already
homed in another study, or an existing study of the same name without its journal. The pilot
catalogue plan is not readable over HTTP; a response whose metric or unit the active plan does
not admit fails at the preview step with the server's reason, before anything is authored.

The older retrospective mode (`--manifest` plus `--responses`) still works for the 72-run
company-history subset built by `scripts.synth_data.select_demo_corpus`.

### Replacing a loaded corpus

A workspace holds one ledger per corpus name, and a load whose manifest fingerprint differs
from the ledger's refuses with `already exists with a different fingerprint`. A regenerated
corpus is loaded with `--replace`:

```bash
python -m app.db.load_demo_corpus --manifest /corpus/alpha_studies/manifest.jsonl \
  --workspace alpha-studies --actor "Sophie" --replace --dry-run
```

Nothing is deleted. Response recomputes leave retained scientific evidence and artifacts
leave dependency rows that the database refuses to delete, so the old corpus stays in the old
workspace. In one transaction `--replace` renames that workspace to
`<slug>-retired-<YYYYMMDD>`, appends `(retired YYYY-MM-DD)` to its name and archives it; creates
an active workspace with the original slug and name; copies every active membership to it and
deactivates the old ones; and grants the new workspace the default retained allowance
(`RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES`). The load then runs into the new workspace and
resumes like any other load. The dry run prints the retirement plan and the counts the old
workspace keeps, and writes nothing. When the ledger already has the manifest's fingerprint,
`--replace` changes nothing and the load resumes in place.

It refuses, writing nothing, when the workspace holds runs no corpus load created, boards or
artifacts, because archiving hides them from members; `--retire-user-content` archives them
with the rest. It also refuses a second replacement of the same workspace on the same day. Run it while
no access request is being approved: an approval that read the old workspace before the
replacement committed admits the new account to the retired one.
After a replacement, author the studies again with a new journal file: the new
workspace has none.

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

The SVG normalizes time and value within each process family so a bioprocess
engineer can judge trajectory shape, phase transitions, substrate/byproduct
behavior, and product accumulation without ethanol or penicillin runs dominating
the shared scale. The strict report fails on negative physical metrics, decreasing
cumulative feeds, and missing family-specific signatures (peak ethanol, methanol, protease,
viscosity, VCD and so on). Family minimums are halved for `underperforming` runs, and a negative
reading in a `pathology` run is reported as a warning because the truth file declares it as an
expected validation flag.

## Layouts

`scripts/synth_data/layouts.py` writes a generated run in the layouts other software
exports, and `scripts/synth_data/workbook_layouts.py` in the xlsx workbooks engineers keep: a
title block, a two-row merged header, typed dates, typed durations, a sheet per run and a
formula column with cached values. `render(runs, layout)` returns the file, and
`answers(runs, layout)` returns, for each run in it, the grammar 1 layout profile that reads
it back. `tests/test_synth_layouts.py` runs every layout over the preview corpus through the
layout-profile executor. It compares the reading with the run's own values, units and times
through an answer key per layout that is declared apart from the writers: the elapsed unit's
hours, the unit spellings, and which columns hold readings and which hold setpoints.

`make intake-public-set` downloads the public third-party files that
`scripts/intake_public_set.jsonl` lists into `backend/generated-data/intake-public-set/`,
refuses any whose size or SHA-256 differs from the ledger, and reports per file what the
plain CSV parser does. It never runs in CI.

## Simulators

Every family runs on one mechanistic reactor core (`backend/scripts/synth_data/organisms/core.py`):
explicit Euler on masses with an exact dissolved-oxygen sub-step, Monod, Haldane, Ratkowsky and Q10
kinetics helpers, oxygen uptake from an electron balance and carbon dioxide evolution from a carbon
balance, a dissolved-oxygen cascade (agitation steps, then airflow, then oxygen enrichment, driven
by a velocity-form PI controller that can unwind slower than it ramps), a ramped temperature
controller, a pulsed base pH controller, sample withdrawal, and carbon, volume and gas closures
that every truth file reports. The `clean_trajectory_carbon_audit` recomputes closure from clean trajectory columns,
including internal carbon pools, before sensor noise and assay sampling. It does not
claim carbon closure for the observed CSV.

Every truth file also carries `balance.species_ledger`. For biomass, the product and every
dissolved species the core integrates (hidden pools included) it gives the inventory
(concentration times volume) at the start and at harvest, the amounts formed and consumed
taken from the integrated rates, the amount delivered by feeds and boluses and the amount
withdrawn in samples, so that per pool formed − consumed = final − initial − delivered +
withdrawn. Each key names its unit: grams (`formed_g`), except CHO biomass, which is in
10^9 viable cells (`formed_10e9_cells`). Biomass consumed is death; product consumed is
proteolysis or hydrolysis. Yeast has no `product` entry because its product is the
`ethanol` species. `truth_metrics.Yxs_formed_*` is biomass formed per gram of carbon source
consumed (glucose; glucose and lactose for Penicillium; glycerol and methanol for Pichia),
and `Yxs_net_*` subtracts death from biomass formed. Both count what samples withdrew, which
`Yxs_observed_g_per_g` does not. Ammonia (CHO, Penicillium) and assimilable nitrogen (yeast,
Bacillus) are outside the ledger: the core does not integrate them as amounts, and the CHO
and Penicillium ammonia and yeast nitrogen columns do not close as amount balances.

CHO exports its simulated amino-acid assay in g/L alongside glucose, plus cumulative
glucose and amino-acid delivery records in kg. The truth sidecar records these in its
existing `assay` and `process` series groups respectively; the metric catalog identifies
them as offline assays and process variables. CHO yield retains its product-mass over
glucose-plus-amino-acid disappearance formula, using these observed exported inputs.

The six families share that core and differ only in their rate laws, feeds and columns:

| Family (`model_key`) | Mechanism the data shows |
|---|---|
| E. coli glucose fed-batch (`ecoli_recombinant`) | Batch glucose sized to exhaust just before feed start; exponential feed cut back at induction; acetate overflow above the respiratory ceiling with a transient post-induction respiratory dip, so only a hard induction at 37 C spills acetate past 2 g/L; soluble fraction falls with temperature (inclusion bodies); kLa ceiling per scale gives the 2,000 L vessel a lower minimum DO. |
| CHO fed-batch mAb (`cho_fed_batch`) | Lag, growth on glucose, glutamine and amino acids, lactate overflow during growth and consumption after the temperature shift, ammonia from glutamine, osmolality staircase from daily boluses and glucose shots, a lysis pool so viability is a balance, and growth-decoupled product that keeps rising after the VCD peak. |
| Pichia methanol induction (`pichia_methanol`) | Glycerol batch and fed-batch, methanol setpoint control with AOX induction lag, methanol toxicity above the 3.65 g/L inhibition threshold, product only after induction, methanol-induction sampling schedule. |
| Yeast aerobic ethanol (`yeast_ethanol`) | Crabtree overflow into ethanol from the first hours, glycerol as redox sink, ethanol tolerance per clone, diauxic ethanol oxidation after glucose depletion. |
| Bacillus secreted enzyme (`bacillus_secreted`) | Overflow split into acetate and acetoin, nitrogen-limited protease secretion with pH-dependent activity, late titer loss by proteolysis, foam proxy. |
| Penicillium penicillin (`penicillium_penicillin`) | Bajpai-Reuss style growth and penicillin kinetics, glucose repression, broth viscosity rising with biomass and falling with lysis, long-batch sampling. |

Every parameter taken from the literature carries a `# source:` line naming the row in
[`synthetic-corpus-sources.md`](synthetic-corpus-sources.md); values no opened source supports are
marked engineering judgement in both places. Per-family tests (`backend/tests/test_synth_<family>.py`)
pin the effect sizes the designed studies rely on, the replicate CV band (5-8 %), closure, and the
anomaly profiles (`underperforming` runs lose 25-50 % of product for a physical reason such as lower
specific productivity and earlier lysis; `process_development` runs double the parameter spread and
carry one deliberate deviation; `pathology` runs keep normal biology and add sensor faults).
