import Lean
import LeaveOneOut
open Spike Spike.Linear

private def line : Mat 3 2 Rat := fun i => (#v[1, (#v[0,1,3]).get i]).get
private def lineInverse : Inverse 2 :=
  ⟨14, fun i => (#v[(#v[10,-4]).get, (#v[-4,3]).get]).get i⟩
private def lineY : Vec 3 Rat := (#v[0,1,5]).get
private def lineH (i : Fin 3) := leverage lineInverse.matrix (line i)
private def lineD (i : Fin 3) := downdate lineInverse.matrix (line i) (1 - lineH i)⁻¹
private def lineC (i : Fin 3) := beta (without line i) (lineD i) (others lineY i)
private def lineR (i : Fin 3) := lineY i - mv line (beta line lineInverse.matrix lineY) i

theorem line_leverage : gramCheck line lineInverse = true ∧
    ∀ i, lineH i = (#v[5/7,5/14,13/14]).get i := by decide +kernel

/-- Each deleted fit is the line through the two remaining points. -/
theorem line_deleted : ∀ i j,
    lineC i j = (#v[(#v[-1,2]).get, (#v[0,5/3]).get, (#v[0,1]).get]).get i j := by
  decide +kernel

theorem line_press : ∀ i, let e := lineY i - dot (line i) (lineC i)
    e = (#v[1,-2/3,2]).get i ∧ (1 - lineH i) * e = lineR i := by
  decide +kernel

/-- Neither the raw residual, the factor `h`, nor an update by the squared error is correct. -/
theorem line_wrong : ∀ i, let e := lineY i - dot (line i) (lineC i)
    let drop := rss line lineY (beta line lineInverse.matrix lineY) -
      rss (without line i) (others lineY i) (lineC i)
    e ≠ lineR i ∧ lineH i * e ≠ lineR i ∧ drop = lineR i * e ∧ drop ≠ e * e ∧
      drop ≠ lineR i * lineR i := by
  decide +kernel

/-- Twelve edge midpoints of the cube and one center run, all zero but the first. -/
private def study : Study 13 :=
  ⟨"r1", ⟨"coded","coded","coded"⟩, "g/L", ⟨⟨-1,1⟩,⟨-1,1⟩,⟨-1,1⟩⟩, none,
   (#v[⟨-1,-1,0⟩, ⟨-1,0,-1⟩, ⟨-1,0,1⟩, ⟨-1,1,0⟩, ⟨0,-1,-1⟩, ⟨0,-1,1⟩, ⟨0,1,-1⟩, ⟨0,1,1⟩,
    ⟨1,-1,0⟩, ⟨1,0,-1⟩, ⟨1,0,1⟩, ⟨1,1,0⟩, ⟨0,0,0⟩]).get,
   fun i => if i = 0 then 4 else 0⟩

private def inverse : Inverse 10 := ⟨16, fun i j =>
  if i = j then (#v[16,2,2,2,4,4,4,7,7,7]).get i
  else if (i = 0 ∧ j.val ≥ 7) ∨ (j = 0 ∧ i.val ≥ 7) then -8
  else if i.val ≥ 7 ∧ j.val ≥ 7 then 3 else 0⟩

private def model : Model :=
  ⟨inverse, beta (design study.points) inverse.matrix study.y, 4/3, 1⟩

theorem study_checked : checked study model = true := by decide +kernel

theorem study_leverage : ∀ i, leverage model.inv.matrix (features (study.points i)) =
    if i.val = 12 then 1 else 3/4 := by decide +kernel

theorem study_fit : FitBox rationals study model := checked_sound _ _ _ study_checked

/-- The first run is the only nonzero one, so the other twelve predict zero for it. -/
theorem study_error : deletedError study model 0 = 4 ∧
    study.y 0 - dot (features (study.points 0)) model.b = 1 := by decide +kernel

/-- Each edge run can be left out; the only center run cannot. -/
theorem study_without (i : Fin 13) :
    (∃ D, RightInverse (without (liftM rationals.cast (design study.points)) i) D) ↔
      i.val ≠ 12 := by
  rw [study_fit.without_inverse_iff, study_leverage]
  split <;> rename_i h <;>
    simp only [h, ne_eq, not_true, not_false_eq_true, iff_true, iff_false] <;> decide +kernel

theorem study_refit : ∃ c, rss (without (design study.points) 0) (others study.y 0) c = 0 ∧
    dot (features (study.points 0)) c = 0 := by
  obtain ⟨c, _, error, drop⟩ := study_fit.leave_one_out 0 (by decide +kernel)
  refine ⟨c, drop.symm.trans (by decide +kernel), ?_⟩
  rw [study_error.1] at error
  change (4 : Rat) = 4 - dot (features (study.points 0)) c at error
  grind

#print axioms without_inverse_iff
#print axioms press
#print axioms rss_update

open Lean in
run_elab do
  for decl in [``total_skip, ``without_solution, ``without_leverage, ``without_reciprocal,
      ``downdate_inverse, ``without_inverse_iff, ``without_inverse_iff_lt, ``beta_without,
      ``coefficients_without, ``influence, ``press, ``rss_update, ``FitBox.without_inverse_iff,
      ``FitBox.leverage_lt_one_iff, ``FitBox.leave_one_out, ``line_leverage, ``line_deleted,
      ``line_press, ``line_wrong, ``study_checked, ``study_leverage, ``study_fit, ``study_error,
      ``study_without, ``study_refit] do
    for ax in ← collectAxioms decl do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{decl} depends on unexpected axiom {ax}"
