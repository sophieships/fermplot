# Verification cases 01–16

See [the verification index](CLOUD.md) for common fixtures, revisions and the result format.

## Statistical decisions and reporting

### 01-sizing — Run-count guarantees

Read docs/contracts/design-sizing.md and backend/app/services/design_planner/{sizing,sizing_probability}.py. Recompute power, width and equivalence by independent integration or closed forms. Reproduce the four-cell reference, verify every candidate through first_found for intact and any-one-loss using explicit row deletions, changing reserves, ties at 1e-10 and no-layout cases. Check the earliest qualifying catalog count without assuming a global optimum.

### 02-split-plot — Split-plot variance and degrees of freedom

Read docs/contracts/study-effects.md and backend/app/services/effects/fit/split_plot.py. Build a separately derived projector or small exact matrix oracle for whole-plot versus subplot covariance and degrees of freedom. Test balanced and asymmetric layouts, confounding, missing levels, equal means, sign and permutation invariants. Compare actual reported terms, standard errors and refusals. Ensure a swapped-stratum control fails.

### 03-equivalence — Equivalence decisions at both boundaries

Check the change in PR #1008 against docs/contracts/{study-effects,analysis-plan}.md and the contrast and equivalence services. Derive the equivalence rule independently using interval inclusion and both one-sided tests. Compare actual calls for raw and transformed scales, unequal weights, sign reversal with swapped margins, zero uncertainty, unequal groups and every representable neighbor of a decision boundary. Distinguish strict from inclusive decisions and produce minimized discrepancies.

### 04-canonical — Quadratic stationary points and ridges

Inspect docs/contracts/study-effects.md and backend/app/services/effects/fit/canonical.py. Derive stationary coordinates, Hessian signatures and objective values independently using exact rational Gaussian elimination, principal minors or Sturm counts for 1 to 5 axes. Vary coordinate permutations, intercept translations, mixed terms, near-zero eigenvalues, repeated eigenvalues and level rescalings. Compare the real production results and thresholds. Include a factor-of-two interaction defect and an eigenvector-sign control.

### 05-mixed — Mixed-factor design audit

Read docs/contracts/design-planner.md and backend/app/services/design_planner/{mixed,metrics,generate}.py. Exhaustively enumerate small mixed numeric/categorical layouts. Independently verify the actual coding, feasible counts, allocation, confirmation reserve, rank and estimability of every emitted plan. Sweep label renamings and legal orderings. Distinguish the stated catalog guarantees from global optimality. Check a deliberate dummy-variable omission and a dropped level.

### 06-screening — Screening and alias structure

Read docs/contracts/study-effects.md and backend/app/services/effects/fit/{screening,aliases,matrix}.py. Construct an exact rational row-space oracle for aliasing and screening estimability. Verify signs and spans on small full and fractional designs, duplicated rows, missing pairs, permuted columns and rescaled coordinates. Seek minimum-size differences in which terms are admitted. Compare production outputs and show which near-rank cases depend on documented tolerances.

### 07-contrasts — Cell means and weighting

Use docs/contracts/study-effects.md and backend/app/services/effects/fit/{cell_means,contrasts,matrix}.py. Reconstruct marginal estimands and covariance by explicit enumeration of all nuisance-factor combinations and independent matrix arithmetic. Test unbalanced replication, missing combinations, duplicate data, reordered levels, controls and interactions. Distinguish equal-cell from observation weights. Demonstrate sensitivity to an altered contrast sign or weight. Do not duplicate equivalence or critical-value audits.

### 08-outliers — Deletion diagnostics

Inspect docs/contracts/study-effects.md and backend/app/services/effects/fit/{outliers,ols,fit_checks}.py. Compare the shipped deleted residuals, outlier flags and influence measures against independent full refits with each row removed. Include leverage one, rank failure, exact lines, heterogeneity, near ties, offsets and row duplication. Verify family thresholds and ties only where specified. Exercise the public caller and retain the smallest reproducible disagreement.

## Software and search invariants

### 09-roundtrip — Numeric display and round-trip parity

Trace frontend/src/lib/{format-number,numeric-extent,level-order,sorted-json}.ts and the backend serializers they serve. Choose one actual numerical result that moves from backend through display. Build a Node or Bun and Python differential harness on synthetic inputs. Check published precision, significant trailing zeroes, signed zero, tiny exponents, halfway cases, locale and order, plus agreement between displayed and computed decisions. Report separately rounding the display and recomputing the decision. Do not change UI.

### 10-ci-selection — Coverage of changed-file test selection

Read AGENTS.md, scripts/{ci_changed,test_changed,backend_import_graph,test_sets}.py and existing gate tests. Derive an independent model of the promised minimum test coverage. Generate synthetic Git diff records for moves, copies, deleted imports, simultaneous backend and frontend edits, caps, contract pins, added tests, reference fixtures and migrations. Ensure the selector includes required tests. Supply a short reproducible fixture for each gap. No CI calls or workflow edits.

### 11-grid-steps — Decimal step and layout invariants

Read docs/contracts/design-planner.md and backend/app/services/design_planner/{settings,generate,preview}.py. Build an independent reference implementation on scaled integers. Generate small domains with offset steps, halfway points, repeated equivalent decimal spellings, reversed bounds, extreme exponents within accepted schema, and sparse endpoints. Verify all proposed coordinates are legitimate and test refusal consistency. Do not duplicate the comparison of efficiency ratios.

### 12-model-terms — Model hierarchy and formula parity

Read docs/contracts/{analysis-plan,study-effects}.md, backend/app/services/analysis_plan_documents.py and backend/app/services/effects/fit/{model,selection,matrix}.py. Derive a separate generator for legal terms, parent hierarchy and column order. Check permutations, omitted parents, degenerate columns, interactions, squares and explicit selections. Compare the public validation route where feasible and the final numerical matrix. Retain counterexamples that separate a schema disagreement from a fitting one.

### 13-leverage-floor — Minimum interval width

Derive the 1/n lower bound for leverage with an intercept from first principles. Check boundary cases of prediction_interval_too_wide in backend/app/services/effects/fit/optimum.py using directed rational intervals, multiplicity, translation and transformed reporting units. Separate sufficient infeasibility from failed local search.

### 14-optimality — Independent global witness

For 1D quadratics, derive the exact feasible intervals of a supported and constrained optimum by isolating polynomial roots. Compare all extrema and the documented tie rule to search_optima in effects/fit/optimum.py. Include disconnected feasible sets, translated data, contact and a tangency. Classify local search misses separately from contract violations.

### 15-confirmation — Frozen and live comparisons

Build a small reference state machine against docs/contracts/analysis-plan.md and study-effects.md, and the actual pure functions for confirmation groups. Exhaustively vary membership, independent units, replicate ties, blocks, missing and zero observations, scale, and snapshot versions. Check inclusive bounds and changed plans. No database needed.

### 16-intervals — Repeated observation uncertainty

Verify the unblocked predicted mean and new-observation intervals in effects/fit/predictions.py against explicit replicated-design calculations. Vary m, degrees of freedom, intercept shift, one vs two sided, zero variance and a raw vs log pair. Test nesting and limiting behavior. Use the existing support and quantile checks.
