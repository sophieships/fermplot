import Lean
import Reparameterize

open Lean.Grind Std
namespace Spike.Linear

section Shear
variable {R : Type} [CommRing R]

/-- Adds `a` times the first feature to the second: with an intercept first, `x` becomes `x + a`. -/
private def shear (a : R) : Mat 2 2 R := fun i j =>
  if i = j then 1 else if i = 0 then a else 0

theorem shear_basis (a : R) : Basis (shear a) (shear (-a)) := by
  constructor <;> intro c <;> funext i <;>
    refine Fin.cases ?_ (Fin.cases ?_ fun k => k.elim0) i <;>
    simp [mv, dot, total, shear] <;> grind

/-- Negating the shift is necessary: reusing `a` is an inverse only when `2a = 0`. -/
theorem shear_same_sign (a : R) (h : Basis (shear a) (shear a)) : a + a = 0 := by
  have := congrFun (h.right (unit 1)) 0
  simp [mv, dot, total, shear, unit] at this
  grind

end Shear

private def pair (a b : Rat) : Vec 2 Rat := fun i => if i = 0 then a else b
private def square (a b c d : Int) : Mat 2 2 Int := fun i j =>
  if i = 0 then (if j = 0 then a else b) else if j = 0 then c else d

private def X : Mat 4 2 Rat := fun i => pair 1 (i.val : Rat)
private def y : Vec 4 Rat := fun i =>
  if i = 0 then 1 else if i = 1 then 3 else if i = 2 then 2 else 5
private def q := pair 1 1
private def limit : Threshold := ⟨.upper, 12, ⟨2, 3⟩⟩
private def claim : Claim 2 :=
  ⟨⟨20, square 14 (-6) (-6) 4⟩, pair (11/10) (11/10), 27/10, 27/20, 3/10, 11/5⟩
private def shifted : Inverse 2 := ⟨20, square 174 (-26) (-26) 4⟩
private def T : Mat 2 2 Rat := shear 5
private def S : Mat 2 2 Rat := shear (-5)

theorem shear_checked : basisCheck T S = true := by decide +kernel
theorem original_checked : gramCheck X claim.inv = true := by decide +kernel
theorem shifted_checked : gramCheck (recode X T) shifted = true := by decide +kernel

theorem shear_moves : recode X T 3 1 = 8 ∧ gram (recode X T) 0 1 = 26 ∧ gram X 0 1 = 6 ∧
    mv S claim.b 0 = -22/5 ∧ mv (tr T) q 1 = 6 := by decide +kernel

theorem original_accepted : fit X y .prediction q (some limit) claim = .accept := by
  decide +kernel

theorem shifted_accepted : fit (recode X T) y .prediction (mv (tr T) q) (some limit)
    {claim with inv := shifted, b := mv S claim.b} = .accept := by
  rw [fit_reparameterized X y .prediction q (some limit) claim shear_checked shifted
    original_checked shifted_checked, original_accepted]

theorem shifted_computed : fit (recode X T) y .prediction (mv (tr T) q) (some limit)
    {claim with inv := shifted, b := mv S claim.b} = .accept := by decide +kernel

theorem wrong_inverse : basisCheck T T = false := by decide +kernel

theorem wrong_inverse_invalid : ¬Basis T T := by
  rw [← basisCheck_iff, wrong_inverse]
  decide

theorem wrong_inverse_moves_predictions :
    mv (recode X T) (mv T claim.b) 0 = 121/10 ∧ mv X claim.b 0 = 11/10 := by decide +kernel

theorem wrong_inverse_rejected : fit (recode X T) y .prediction (mv (tr T) q) (some limit)
    {claim with inv := shifted, b := mv T claim.b} = .reject := by decide +kernel

theorem stale_certificate_rejected : fit (recode X T) y .prediction (mv (tr T) q) (some limit)
    {claim with b := mv S claim.b} = .reject := by decide +kernel

private def merge : Mat 2 2 Rat := fun _ _ => 1

theorem merge_singular (B : Mat 2 2 Rat) : ¬Basis merge B := fun h => by
  have same : mv merge (pair 1 (-1)) = mv merge (pair 0 0) := by
    funext i
    revert i
    decide +kernel
  have := congrFun ((h.left _).symm.trans ((congrArg (mv B) same).trans (h.left _))) 0
  revert this
  decide +kernel

open Lean in
run_elab do
  for thm in [``gram_recode, ``rss_recode, ``basis_iff, ``basisCheck_iff, ``basis_sound,
      ``moved_inverse, ``inverse_exists_iff, ``inverse_moved, ``beta_moved, ``fitted_invariant,
      ``prediction_invariant, ``leverage_invariant, ``residual_invariant, ``certified_invariant,
      ``fit_reparameterized, ``least_squares_back, ``shear_basis, ``shear_same_sign,
      ``shear_moves, ``original_accepted, ``shifted_accepted, ``shifted_computed,
      ``wrong_inverse_invalid, ``wrong_inverse_moves_predictions, ``wrong_inverse_rejected,
      ``stale_certificate_rejected, ``merge_singular] do
    for ax in ← collectAxioms thm do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{thm} depends on unexpected axiom {ax}"

end Spike.Linear
