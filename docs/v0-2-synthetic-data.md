# v0.2 Synthetic Data

Last reviewed: 2026-05-19.

The v0.2 queue uses deterministic synthetic bioprocess fixtures for quality-rule,
derived-metric, and comparison-UI verification. The generator lives in
`backend/scripts/synth_data/` and writes new artifacts under `backend/sample-data/v2/`
so the existing v1 sample CSVs remain unchanged.

For the larger generated company-history corpus, see
[`company-scale-synthetic-data.md`](company-scale-synthetic-data.md).

## Generate Fixtures

From `backend/`:

```bash
uv run python -m scripts.synth_data.generate --campaign quality_rule_test_suite --out sample-data/v2/qa
uv run python -m scripts.synth_data.generate --campaign comparison_25run_screen --out sample-data/v2/comparison_screen
uv run python -m scripts.synth_data.generate --campaign company_history_preview --out sample-data/v3/company_history_preview
uv run python -m scripts.synth_data.generate --campaign company_history_1k --out generated-data/company_history_1k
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

## Balance Assumptions

The E. coli glucose fixture treats glucose as C6H12O6, reports biomass carbon
with a 0.488 g-C/g-DCW fraction, and reports product carbon with a 0.53 g-C/g
fraction. The simulator derives CER from substrate carbon not retained in
biomass or product, then the truth sidecar independently recomputes carbon
closure from emitted trajectory columns:

- residual substrate carbon from final glucose concentration and vessel volume
- biomass carbon from dry-cell-weight gain
- product carbon from final product concentration
- off-gas CO2 carbon from integrated CER
- soluble byproduct carbon from the simulator's modeled overflow/decay pool

`balance.independent_carbon_audit.closure_fraction` must stay within 2%. Gas
closure is checked separately by reconstructing OUR/CER from outlet gas
fractions, with a 5% tolerance.

## Campaigns

- `quality_rule_test_suite` includes clean, spike, flatline, warmup, impossible,
  range-excursion, and dropout recipes for #171.
- `comparison_25run_screen` includes 25 E. coli fed-batch runs with feed/induction
  variability and three intentionally low-product runs for #178/#179 visual checks.

## Contract Boundaries

The generator is fixture tooling only. It does not change curated `Measurement` as the
public read surface, does not mutate curation paths, and does not change metric
identity. Later v0.2 issues ingest or display these files through existing APIs.
