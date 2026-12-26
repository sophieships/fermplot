# Single-run deletion

[Deletion.lean](Deletion.lean) checks the exact identities behind the
[planner's single-run comparison](../../docs/contracts/design-planner.md#sheets-and-order).
Let H invert XᵀX. For row x at index i, write z = Hx, h = xᵀz and Y for X
with row i set to zero. This preserves the indices and gives the same Gram
matrix and null space as deleting that row.

## Exact results

The proofs in `Support.Deletion` cover arbitrary dimensions over an ordered
field. Rank loss means that some nonzero coefficient vector b satisfies Yb = 0.

- `Inverse.loss_iff` proves that rank drops exactly when h = 1.
  Every deletion from a square design loses rank. Deleting either copy of a
  repeated row preserves rank and gives the same inverse.
- Otherwise `Inverse.update_inverse` proves K = H + zzᵀ/(1 − h) inverts YᵀY.
  The target variance is Kₜₜ and the trace increases by ‖z‖²/(1 − h).
- `Inverse.off_diagonal` gives o = ∑ⱼ≠ᵢ (Xⱼᵀz)² = h(1 − h).
  The sum vanishes for a zero row as well as for a rank loss.
  When o ≠ 0, `Inverse.fast` gives Kₜₜ = Hₜₜ + h zₜ²/o and
  o tr(K) = o tr(H) + h ‖z‖².
- `Inverse.clear` proves that o > τ² (o tr(H) + h ‖z‖²) implies
  ‖Yb‖² > τ² ‖b‖² for every nonzero b. The threshold τ is a parameter.
- `factor_terms` identifies the planner's products when U = XW and
  H = WWᵀ hold exactly, including z = W uᵢ and Xⱼᵀz = uᵢᵀuⱼ.
- `remove_norm_le` proves ‖Yb‖² ≤ ‖Xb‖² for every b. Given largest singular
  values as attained maxima on unit vectors, `cutoff_le` proves
  σₘₐₓ(Y) max(n − 1, p) ε ≤ σₘₐₓ(X) max(n, p) ε for ε ≥ 0.
- `planner_clear` combines those results. If the exact U and W products
  pass the trace test at 100 times the intact cutoff, then ‖Yb‖ exceeds
  the deleted design's cutoff times ‖b‖ for every nonzero b.

## Replay boundary

[replay_deletion.py](replay_deletion.py) computes each deleted Gram matrix
from the retained integer rows. [DeletionReplay.lean](DeletionReplay.lean)
checks the encoded coordinates against the supplied float ratios and checks
the intact inverse with `Fit.valid`. For every accepted record, `accept_sound`
proves each rational deletion result and an attained worst result over the
proposed rows. A missing variance denotes rank loss and outranks every finite
value. The interpreter evaluates the Python records. The kernel checks a
three-row example with maximum 1/2 and rejects the smaller attained value 1/5.

The numerical check compares `worst_variance` with fresh `Precision` fits in
canonical order. It also compares against exact values away from the rank
cutoff, including a blocked quadratic design with 20 runs and 12 coefficients.
Near the cutoff it checks finite refits and an instance of numerical rank
loss despite full exact rank. With two existing slope values at ±g and two
proposals at zero, g equal to 141 or 142 times 2⁻⁵⁰ puts the trace bound
on opposite sides of the refit threshold. The decision must detect
changing the cutoff multiplier from 100 to either 99 or 101.

Three targets on one design put the worst loss on the fast path, the first
refit and the last refit. Controls replace the fast maximum and skip each
refit in turn. The reference keeps the existing rows in place and sorts
proposals lexicographically without the production sorter. It detects both a
missing sort and a reversed sort by comparing actual refit inputs against
canonical deletions even when row order leaves the numerical result unchanged.
Perturbing the intact weights tests use of the update and independence from
the intact variance when all losses need refits.

These comparisons sample the Python implementation. The proofs do not bound
rounding in the SVD, the branch decision, or the resulting variances.
