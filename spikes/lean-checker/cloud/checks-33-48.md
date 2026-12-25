# Verification cases 33–48

See [the verification index](CLOUD.md) for common fixtures, revisions and the result format.

## Support and coding corrections

### 33-point-correction — Repair both support errors

Review the candidate changes to FittedRegion, prediction and final candidate reporting. Verify that the fit caches exact integer Gram data consistently. Compare exact leverage with the exact training maximum including the specified slack. Preserve outside-range, categorical and block semantics. Exercise fixtures A and B, with sign-reversing controls. Keep the candidate as a patch.

### 34-box-correction — Prove a whole tolerance box

Check the candidate certificate on the row intervals in equipment_bounds.py against an independent vertex calculation. For center c, radius r and inverse Gram H, use cᵀHc + 2rᵀ|Hc| + rᵀ|H|r as an upper bound. Check fixture C, zero width and ordinary narrow boxes. Prove containment and quantify inconclusive results, with an independent small-dimensional vertex oracle.

### 35-fast-path — Make exact support affordable

Design a fast interval filter over scaled integer Gram or certified QR data with exact fallback only near the boundary. Derive rounding and comparison guards. Benchmark build and amortized query costs across 3, 10 and 28 columns. Expose memory and bit growth. A wrong decisive label disqualifies the filter.

### 36-independent-support — Third implementation of support

Compute the exact reference using determinant ratios of augmented Gram matrices or a rational orthogonal decomposition, independently of inverse-based code. Test A–C, rank loss, powers of two, row permutations and near-contact queries. Report signed distance, Q error, inverse error and arithmetic error separately.

### 37-block-support — Support for blocks and averages

Construct blocked and categorical examples where a setting exists in one block only. Compare each actual block row and the equally weighted average to a separate Gram oracle. Demonstrate why a tested-setting shortcut may be unsound. Include empty and unseen categories and strict block correspondence.

### 38-repair-cost — Measure support decisions in a real search

Build a benchmark and regression harness for the same fit evaluated at many candidate points. Compare shipped and exact support on ordinary and nearly collinear inputs. Report preparation, query, full-grid and end-to-end cost separately. Check that candidate generation and final reporting use consistent decisions.

### 39-coded-decimal — One rounding for numeric coordinates

Produce a candidate shared decimal-to-coded reference for the design, prediction and planner paths. Convert exact decimals to fractions before the single rounding to binary64. Include the decimal string in E, axial points, near endpoints, cancellation and a context sweep. Show which caller accepts the inputs. Benchmark and identify any contract/version change.

### 40-round-trip — Preserve physical endpoints

Derive the round-trip guarantee for natural_value then coded_value. Enumerate adjacent representable input values at both endpoints, changing offset, width, sign and context. Identify which part loses a bit and whether the public range decision changes. Supply a separate exact-decimal reference and explicit counterexamples or bounds.

## Inference and allocation checks

### 41-pure-error — Reconcile nested residuals

Use fixture D to test whether zero total residual and positive pure error can coexist under the current policy. Derive a single consistent rank and rounding model for both spaces, then implement a small candidate patch and discriminating regression. Never clamp away the symptom without checking the estimand.

### 42-pure-oracle — Independent blocked decomposition

Compute exact pure error and lack of fit by graph incidence or orthogonal contrasts. Check disconnected block-by-cell components, repeated cells and rank-deficient blocks. Compare both decimal and stored binary interpretations. Derive degrees of freedom without a floating rank heuristic.

### 43-weak-direction — Independent residual scaling

Construct a singular-value sweep with a response along the weakest retained direction. Record when the fitter zeroes a genuine residual. Compare a second refinement, exact rational projections, model rejection and several response origins. Tie differences to actual reported tests.

### 44-confidence-budget — Quantify simultaneous critical value error

Benchmark nearly singular correlation families in effects/fit/critical_values.py. Use a second, deterministic integration route with convergence diagnostics. Track tail probability and critical value errors separately. Determine whether the discrepancy changes a returned comparison. Do not impose an undocumented tolerance.

### 45-multiplicity — Test simultaneous interval semantics

Trace the exact number of limited responses, one- or two-sided thresholds and inactive responses through the final interval. Compare with independently computed small families at equal and unequal thresholds. Include inactive duplicates, zero variance, and a case where changing family size reverses a decision.

### 46-scale-invariance — Certify monotone response transformations

Derive which reported interval and limit decisions must be invariant under positive rescaling, translation and log transformation, including reporting-scale strict comparisons and underflow. Exercise actual callers. Separate mathematically invalid transformations from implementation failures.

### 47-sensitivity — Prove a global allocation bound independently

Reconstruct the planner efficiency argument via a supporting hyperplane or primal-dual inequality, including held information. Supply a small exact checker with a fractional competitor search. Report independently established inequalities for D, I and a specified contrast and a counterexample to freeing fixed rows.

### 48-calendar — Prove catalog exhaustion semantics

Use a finite reference model for capacity, reserve and loss policies. Verify that a range of counts marked impossible, unresolved or unexamined means exactly what the returned preview says. Include early termination and boundaries at the cap. Do not repeat the numeric integration in 01.
