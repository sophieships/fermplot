# Verification cases 49–64

See [the verification index](CLOUD.md) for common fixtures, revisions and the result format.

## Foundational Lean proofs

### 49-formal-pure — Formalize pure error monotonicity

Use NestedRSS to verify the inclusion of the actual model in the larger point-and-block subspace. Check that minimized total RSS dominates pure error. Include zero and strict cases, prove a computable contradiction witness, and connect fixture D.

### 50-formal-gram — Prove a division-free support comparator

For integer-scaled rows, prove correctness of comparing query and maximum training quadratic forms by cross multiplication with positive determinant and exact 1000000001/1000000000 slack. Use RowOrder and the existing integer comparisons to cover common scaling and row permutation. Include an equality control.

### 51-formal-coding — Formalize the physical coding round trip

For positive half ranges, prove exact inverse, range preservation, error transport, and uniqueness of a nearest finite code for a rational point away from ties. Isolate the ties-to-even case. Include E and signed-endpoint examples.

### 52-formal-grid — Efficient top-k search with unresolved points

Prove a streaming constant-space champion and best-unresolved challenger agree with exhaustive lexicographic choice. Show a prefix can only certify a winner with an adequate bound for every unseen point. Include a false early-stop example and a finite executable test.

### 53-formal-centering — Response-origin transport

Prove invariance of residuals, leverage and interval decisions when a constant is added to every response and the corresponding limit in a model with a certified intercept. Identify exactly why a missing intercept breaks the result. Include a large translation control.

### 54-formal-block — Eliminate nuisance blocks

Prove a finite-dimensional residualization identity for a response, treatment design and independent block columns. Derive when the Schur complement preserves fitted treatment effects. Test a small exact blocked design and a singular nuisance space.

### 55-formal-nesting — Prove interval nesting

For known variance, nonnegative leverage and fixed critical value, prove the confidence interval lies inside the prediction interval for m units, and that the latter shrinks with increasing m. Formalize the square-root-free version with zero and equality cases, plus an executable check.

### 56-formal-family — Prove the finite family error budget

Prove the weighted finite-union bound for a discrete probability space and derive a sufficient simultaneous one-sided error budget. Include dependent events and a sharp example. Explicitly separate distributional assumptions from the deterministic interval tests.

## Independent review and integration

### 57-schema — Single reproducible evidence format

Check the existing collector and the result format against real output files, then close any demonstrated gaps. Reject duplicates, missing revisions, failed controls, inconsistent totals and false claims of execution. Demonstrate it on synthetic accepted, failed and blocked reports. Keep the recorded application revision with each result.

### 58-counterexamples — Reduce and replay numerical disagreements

Build a deterministic reducer for failing rational matrices or point sets that removes rows or columns, reduces denominator and shrinks perturbations while retaining the actual disagreement and admission rules. Preserve the original artifact. Use A or B and a control that no longer fails.

### 59-reproducibility — Separate platform behavior from mathematics

Build a portable, single-thread rerun harness that records runtime, numerical library, architecture, precision and rounding context without any private identifiers. Compare native and independent arithmetic on A–E. Require controlled differences. Never infer cross-platform agreement from one machine.

### 60-translation-tests — Certify semantic parity of exports

Pick one fitted-result export from backend/app/services/artifact_effects.py and its serialized source. Recompute displayed estimates, availability, interval labels and rounding from the source object. Verify that changing one status, unit or boundary changes the reported evidence consistently. No stored user data.

### 61-policy-map — Trace every downstream decision

Trace the public paths from a support decision to visible status, grid blank, optimum, tolerance answer and saved evidence. Add runnable tests on A–C showing which downstream outcomes change and which stay invariant. Provide a minimal versioning and compatibility checklist grounded in actual call sites.

### 62-repair-challenge — Independent counterexamples to proposed repairs

Build blind pathological fixtures before reading any candidate patch. Discriminate wider slack, membership shortcuts, same-factor maximum, interval filtering and exact comparison. Apply proposals in an isolated scratch copy once available. Reject any new false support or false clearance.

### 63-combined-regression — Cross-check the best corrections together

Create a clean integration harness over submitted patches and new modules. Verify the base revision, run git apply --check in an isolated disposable copy and test both patch orders if files overlap. Exercise supported points, boxes and fit diagnostics together. Reproduce the combined revision against the standalone correction and the equivalence change. Retain each numerical rule and verify the new input digest.

### 64-release-evidence — Reproduce the strongest result from scratch

Independently select the highest-consequence completed result for which executable evidence exists, starting with false acceptance. Rerun against the actual stated base, challenge its strongest assumption and publish a technical evidence packet inside the project. Include minimized data, rerun command, result, counterevidence and a clear ship or hold recommendation. No merges or deployment.
