# v0.2 Synthetic Data

Last reviewed: 2026-05-18.

The v0.2 queue uses deterministic synthetic bioprocess fixtures for quality-rule,
derived-metric, and comparison-UI verification. The generator lives in
`backend/scripts/synth_data/` and writes new artifacts under `backend/sample-data/v2/`
so the existing v1 sample CSVs remain unchanged.

## Generate Fixtures

From `backend/`:

```bash
uv run python -m scripts.synth_data.generate --campaign quality_rule_test_suite --out sample-data/v2/qa
uv run python -m scripts.synth_data.generate --campaign comparison_25run_screen --out sample-data/v2/comparison_screen
```

From the repository root, the equivalent module path is:

```bash
cd backend
uv run python -m scripts.synth_data.generate --list
```

Each run emits:

- `run_<seed>_<recipe>.csv` — observed multi-frequency CSV shaped like the existing
  FermPlot sample data.
- `run_<seed>_<recipe>.truth.json` — input parameters, balance checks, truth metrics,
  pathologies, and expected validation flags.

## Campaigns

- `quality_rule_test_suite` includes clean, spike, flatline, warmup, impossible,
  range-excursion, and dropout recipes for #171.
- `comparison_25run_screen` includes 25 E. coli fed-batch runs with feed/induction
  variability and three intentionally low-product runs for #178/#179 visual checks.

## Contract Boundaries

The generator is fixture tooling only. It does not change curated `Measurement` as the
public read surface, does not mutate curation paths, and does not change metric
identity. Later v0.2 issues ingest or display these files through existing APIs.
