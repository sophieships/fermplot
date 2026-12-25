# Verification cases 17–32

See [the verification index](CLOUD.md) for common fixtures, revisions and the result format.

## Design and regression assurance

### 17-identifiability — Categorical reference invariance

Generate full-rank and deliberately deficient categorical designs under multiple reference levels. Prove or verify the corresponding change-of-basis map and compare predictions, covariance and joint tests across actual fits. Identify what legitimately changes. Link each oracle row to actual effect model columns and transforms.

### 18-rounding — Decimal presentation proof

Locate the backend reporting functions actually used for exported prediction estimates. Build an independent sign-aware rational reference for each exposed rounding mode. Exercise decimal-to-binary halfway neighbors, significant-digit carries, zero, powers of ten, tiny positive values and negative endpoints. Verify that unrounded values govern decisions and trace a complete production example.

### 19-allocations — Design-loss frontier

Read docs/contracts/design-planner.md. For small fixed-count sheets independently reconstruct the one-run-loss precision frontier by deleting each row, refitting explicitly, and checking condition and degrees-of-freedom refusals. Distinguish repeated rows, prior information, held rows, confirmation reserve and independent copies. Test the production metrics. Sizing belongs to 01.

### 20-prior — Prior observations and partial data

Verify eligibility, deduplication, weighting and rank of prior information in backend/app/services/design_planner/{history,preview,metrics}.py. Build an exact incidence-table model, compare the resulting design matrices and block counts with production. Include withheld and repeated histories and mixed missing cells. Do not touch database state.

### 21-tie-rules — Deterministic constrained search

Trace documented tie tolerances in study-effects.md through effects/fit/optimum.py. Supply controlled candidate lists, repeated objectives, permutation sweeps, epsilon chains, coordinate sign reversals, categorical ties and translated objectives. Compare selection to the contract independently of numerical optimization. Find or prove whether arrival order matters.

### 22-search-budget — Bounded search semantics

Model the documented search and early-stop accounting of the design planner in backend/app/services/design_planner/generate.py, using synthetic integer lists. Exercise boundary counts, duplicate candidates and deterministic seeds. Verify no output overstates the search completed. Derive an independent count formula when possible and a small exhaustive verifier otherwise.

### 23-coefficient-tests — Partial F and sums of squares

Find the shipped nested-model or partial F calculations in effects/fit and their contracts. Reconstruct independent exact projection operators for small datasets and compare reduction in residual sum of squares, degrees of freedom and term tests. Include confounding, column permutation, translated outcomes, repeated rows and zero residual scale. Exclude lack-of-fit and outlier calculations already under separate review.

### 24-versioning — Reproducible regression detection

Analyze scripts/check_scientific_versions.py and the regression fixtures as a software change-detection problem. Construct a temporary synthetic history and independently specify which version changes should be required. Test added, renamed and deleted fixture files, model tags and combinations of independent calculations. No actual repo history edits, GitHub writes or CI requests.

## Lean extensions

### 25-press — Complete the PRESS theorem

Use Press and LeaveOneOut to check the identity for the sum of squared leave-one-out residuals on actual fits. Derive a total or computable checker with a specific refusal for leverage 1. Demonstrate exact examples against brute-force refits.

### 26-multilimit — Prove conjunction over finite response limits

Import BoxDecision and relevant support lemmas. Design a verifier for a nonempty list of distinct named limits over the same physical box with separate certified models. Prove every successful report implies all inequalities at every point, and show that omitted or repeated entries and mismatched boxes fail. Do not claim joint statistical coverage.

### 27-refinement — Prove subdivision completeness with slack

Inspect Bernstein, Degree, Tensor and BoxCover. Prove a quantitative variation bound on a restricted Bernstein patch that yields a finite subdivision depth for a strictly positive margin, first in one dimension and then tensor axes if feasible. Give a valid counterexample for zero slack, and state the exact class covered.

### 28-grid-regret — Certify ranking under numeric error

Use Grid and GridRegret. Connect point score intervals to real searches. Prove a sound sufficient condition for a unique best setting and a quantitative regret bound for overlapping intervals. Preserve lexicographic ties and unresolved competitors, including the production order of reported scores. Include an exact-tie example where approximate rankings disagree.

### 29-rank-update — Prove a one-row information update

Import Gram and Interpolation. Derive the inverse and leverage update when one exact design row is added, including the denominator sign and monotonicity for arbitrary queries. Show how it composes with deletion under the correct rank conditions. Test exact rationals and a singular case.

### 30-affine-composition — Certify repeated-source transformations

Import AffineBounds. For a chain of two affine maps, prove the composed bound computed using original source identities, including open endpoints and cancellation, is contained in naive independent propagation and is attainable under explicit hypotheses. Include a strict-containment example with a repeated source.

### 31-interval-decision — Check predictive limits with uncertain coefficients

Inspect FitBounds, Covariance and FitClearance. Exercise the computable sufficient criterion for strict pointwise one-sided clearance using the stored coefficient and residual enclosures together with a supplied verified quantile bracket. Prove it over ordered embeddings, handling zero variance, negative means, both sides and equality at contact. Keep the input checker distinct from external assumptions.

### 32-recoding — Prove general model recoding invariance

Extend the Reparameterize proof to production encodings. Check that least squares, leverage, RSS and deleted residuals are invariant under any certified invertible rational change of feature coordinates. Give an executable two- or three-column witness with translation and scale, and a negative singular control. Avoid duplicate work on the three-axis specialization in Natural.
