# Company-Scale Synthetic Data

Last reviewed: 2026-05-22.

The company-history synthetic corpus extends the v0.2 fixture generator into a
larger demo and stress-test data source. It is generated on demand so the full
1,000-run corpus does not live in git. A 12-run preview is committed under
`backend/sample-data/v3/company_history_preview/`.

## Generate

From `backend/`:

```bash
uv run python -m scripts.synth_data.generate --campaign company_history_preview --out sample-data/v3/company_history_preview
uv run python -m scripts.synth_data.generate --campaign company_history_1k --out generated-data/company_history_1k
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

## Local Demo Load

With a local database configured, load a generated corpus through the existing
ingestion pipeline:

```bash
uv run python -m scripts.synth_data.load_corpus --manifest generated-data/company_history_1k/manifest.jsonl
```

The loader seeds metric definitions, creates runs/data sources, ingests CSV
measurements, and materializes synthetic run events, phases, samples, and assay
results from the manifest and truth sidecars.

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
