# Company-Scale Synthetic Data

Last reviewed: 2026-07-17.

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
downgrade procedure, use [`workspace-demo-runbook.md`](workspace-demo-runbook.md).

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

The simulators are intentionally lightweight but encode recognizable signatures
from published and public bioprocess examples: E. coli acetate/overflow behavior,
CHO lactate switching and ammonia stress, Pichia glycerol-to-methanol induction,
yeast ethanol/glycerol fed-batch ranges, and IndPenSim-style golden-batch
deviation analysis.
