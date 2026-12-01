# Biomass yield scoring on the holdout campaign, 2026-11-15

What the reactor balance's biomass yield on glucose (`contracts/reactor-balance.md`) reads
against the generator's species ledger, on the holdout campaign of
`docs/evidence/2026-11-15-analysis-scoring-holdout.md` regenerated at generator revision
`v4-mechanistic-6`, which adds the ledger to each truth file. The 180 CSV files are
byte-identical to that file's corpus and no truth value it used changed, so its other rows
stand.

Measured on Sophie's laptop (macOS) with `make analysis-scoring CORPUS=<directory>` on the
branch `feat/2066-scoring-harness` at the commit that adds this file: main at `841673547`
plus the growth-window change of #2071 and the harness.
`docs/analysis-scoring.md` defines the row.

```text
quantity                   model                     n  refused  median     p95     max  limit          result
biomass_yield_on_glucose   bacillus_secreted        15        0   3.70%  12.43%  12.43%  5% / -         pass
biomass_yield_on_glucose   ecoli_glucose_baseline    7        0   3.72%   9.32%   9.32%  - / -          too few runs
biomass_yield_on_glucose   ecoli_recombinant        44        0   3.28%   8.90%  10.36%  5% / 12%       pass
biomass_yield_on_glucose   penicillium_penicillin   14        0   4.10%  11.23%  11.23%  5% / -         pass
biomass_yield_on_glucose   yeast_ethanol            29        0   4.52%   8.36%   9.37%  5% / 12%       pass
biomass_yield_on_glucose   ALL                     109        0   3.98%   9.46%  12.43%  5% / 12%       pass
```

- The 109 runs are every run with dry cell weight and a glucose pool. Pichia has no
  glucose and CHO counts cells, so neither is in the row.
- Penicillium is fed glucose throughout; its row tests the delivered-mass term.
- The ledger's worst closure residual (formed minus consumed against final minus initial
  minus delivered plus withdrawn) over the 180 runs is 1.4e-6 of the larger side.
- On the 95 glucose-only runs the signed median error is -0.9%: the balance is not
  biased against the ledger.

Not measured: a yield on a carbon source other than glucose, a yield over part of a run,
and biomass counted in cells.
