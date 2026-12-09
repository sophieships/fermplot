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
upload layout, and ingests measurements. Each run declares [working volume](contracts/run-volume.md)
on the simulated `Vessel Volume (L)` channel. Development preview refresh can replace that
declaration. A declaration changed by a person blocks refresh. The loader places the manifest's
events and phases on the run clock. Each run has typed `inoculation` and `final_harvest` events
and a timed production anchor. The anchor is `induction` for E. coli and Pichia,
`temperature_shift` for CHO, and `production_start` for Bacillus, Penicillium, and yeast ethanol.
Yeast ethanol uses feed start for both its production anchor and production phase boundary. A
run's assay columns become an assay upload of their own: a second, `assay` source on the run,
whose long CSV the loader writes beside the corpus CSV and ingests through the product assay path,
so its samples and results sit on assay acquisitions and each generation writes one audit row. The time-series
source retains the original CSV and records the transferred assay columns in its interpretation
options. Ingestion and reprocessing skip those columns. An assay column without a usable unit,
such as Foam Proxy, stays in the time-series source.

Runs and both source interpretations use the site timezone. Redwood City uses
`America/Los_Angeles`, Durham uses `America/New_York`, Basel uses `Europe/Zurich`, Singapore uses
`Asia/Singapore`, and Cork uses `Europe/Dublin`. The loader's `--timezone` supplies the zone for
entries outside those sites.
A run loaded before assays were an upload of their own is adopted with a warning and keeps its
assays where the older loader wrote them; replacing the corpus reloads them.
Re-running the same corpus is idempotent. An existing run under a stable key is adopted only
when its entry matches the one that loaded it: the same artifact bytes, events, phases,
`run_start_day` and every other run field. Only the corpus-level fields may differ: corpus
name, campaign, fingerprints, run and measurement counts, generator revision and artifact
paths. Any other difference fails that entry with `changed <fields> under corpus key <key>`,
and the ledger does not complete.
Loads of one workspace hold its session-scoped advisory lock for the whole load, so a load that
finds the ledger still `running` was left by a loader whose connection is gone (a crash, or an
earlier `--limit` load); it takes the ledger over and says so in a warning. Each attempt at an
entry starts clean: a failed attempt keeps no disposition, run or completion time from an earlier
one.

For the complete guarded acceptance, reset/rebuild, persona-review, inventory, orphan-recovery, and
baseline-rebuild procedure, use [`workspace-demo-runbook.md`](workspace-demo-runbook.md).

## Designed alpha experiments

The alpha demonstration corpus is the generated `alpha_studies` campaign: about 180 runs
covering nine designed experiments (an E. coli induction DoE in two blocks, a CHO feed-strategy
DoE, a Pichia methanol-setpoint optimisation, a yeast clone comparison, a Bacillus medium × pH
factorial with a control and a never-executed blank, an E. coli scale-up ladder, a completed
24-batch CHO manufacturing campaign, a penicillin golden-batch characterisation and the
unchanged seven sensor-pathology fixtures), plus eight unassigned history runs per program that
the reference runs are borrowed from. The definitions live in
`backend/scripts/synth_data/studies/definitions.py`; `recipes.py` turns each executed unit into
a `CampaignRun` whose planned factor values reach the simulator through the `RunRecipe`
planned-condition fields (`production_temperature_c`, `inducer_mm`, `feed_bolus_percent_per_day`,
`temperature_shift_h`, `methanol_setpoint_g_l`, `ph_setpoint`, `clone`, `medium`, `scale_l`).
Run names follow a site convention (`ECP101-DOE08-U07`), seeds are fixed per experiment and unit,
and inoculations fall on weekdays spread the way each experiment would really run. Block 2 of the
E. coli DoE runs on a second lot of the current medium (`M1-L2`, about 5 % lower titer). The
block is each unit's `block_label`, not a factor: a factor that copies the blocks is
confounded with them and the effects model refuses it.

Generate it into an ignored or operator-owned directory:

```bash
cd backend
uv run python -m scripts.synth_data.generate --campaign alpha_studies --out generated-data/alpha_studies
```

Besides `manifest.jsonl`, the generator writes a `studies.json` sidecar (schema in
`backend/app/db/corpus/studies.py`, version 1). It carries every experiment's factors and levels,
all design units with roles, replicate groups, blocks and notes, the planned values, the
`recorded` values read back from each run's truth JSON `recorded_conditions` (null for the blank
and unexecuted units), references, responses by metric code and unit symbol, and the lifecycle
target. A response event window names its catalog `event_kind`. The corpus loader ignores the
sidecar; load the manifest with `app.db.load_demo_corpus`
as usual, first with `--dry-run`.

Then author the experiments through the authenticated command API:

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
For each design the adapter creates the experiment, puts the factors, puts all design units (including
the blank and unexecuted ones, which bind no run), binds the executed units to their runs,
puts planned and recorded conditions (recorded provenance names the truth file and run key),
adds the references, previews each response against a representative run before authoring it,
recomputes every run × response pair, awaits the batch, and finally moves the experiment to the
sidecar's lifecycle state — completing it with the stored conclusion where the sidecar says so.
Binding runs already makes a planned experiment active, so `start` is only sent when needed.

Journal semantics are unchanged: each command body, idempotency key, original If-Match and
receipt is retained before the next command runs, an interrupted invocation replays from the
same journal, and the adapter refuses a different plan, principal or deployment, a run already
homed in another experiment, or an existing experiment of the same name without its journal. The pilot
catalogue plan is not readable over HTTP; a response whose metric or unit the active plan does
not admit fails at the preview step with the server's reason, before anything is authored.

The older retrospective mode (`--manifest` plus `--responses`) still works for the 72-run
company-history subset built by `scripts.synth_data.select_demo_corpus`.

### Replacing a loaded corpus

A workspace holds one ledger per corpus name, and a load whose manifest fingerprint differs
from the ledger's refuses with `already exists with a different fingerprint`. The development
bootstrap is the one exception: with `ENV=development` it replaces the Fictional Company
History preview in place, and it keeps the old preview when anything a person made depends on
the preview's runs. Elsewhere a regenerated corpus is loaded with `--replace`:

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
After a replacement, author the experiments again with a new journal file: the new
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
- The metric catalog is seeded (`python -m app.db.seeds.runner metrics`). For gas
  declarations, `airflow_lpm` needs canonical `mol/h` and the inlet and outlet gas
  fractions need `%`. New catalogs seed those units. Apply the canonical unit plans
  to an existing catalog that still lacks them.
  [Canonical unit setup](ops/empty-database-bootstrap.md)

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

## Simulators

The reactor core and the six organism families are described in
[`synthetic-corpus-simulators.md`](synthetic-corpus-simulators.md).
