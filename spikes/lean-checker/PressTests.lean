import Lean
import Press
open Spike Spike.Linear

private def line : Mat 3 2 Rat := fun i => (#v[1, (#v[0,1,3]).get i]).get
private def lineFit : CertifiedDesign line :=
  ⟨⟨14, fun i => (#v[(#v[10,-4]).get, (#v[-4,3]).get]).get i⟩, by decide +kernel⟩
private def lineY : Vec 3 Rat := (#v[0,1,5]).get
/-- The lines through each pair of points. -/
private def lineRefits (i : Fin 3) : Vec 2 Rat :=
  (#v[(#v[-1,2]).get, (#v[0,5/3]).get, (#v[0,1]).get]).get i

/-- The left-out errors are 1, -2/3 and 2. The residual sum of squares is not the answer. -/
theorem line_press : pressSum lineFit lineY = some (49/9) ∧
    rss line lineY (beta line lineFit.inv.matrix lineY) = 2/7 := by decide +kernel

theorem line_refits : (∀ i, rss (without line i) (others lineY i) (lineRefits i) = 0) ∧
    (total fun i => (lineY i - dot (line i) (lineRefits i)) *
      (lineY i - dot (line i) (lineRefits i))) = 49/9 := by decide +kernel

theorem line_spec : ∃ c : Fin 3 → Vec 2 Rat,
    (∀ i, Refit (without (liftM rationals.cast line) i)
      (others (liftV rationals.cast lineY) i) (c i)) ∧
    rationals.cast (49/9) = total fun i =>
      (rationals.cast (lineY i) - dot (liftM rationals.cast line i) (c i)) *
        (rationals.cast (lineY i) - dot (liftM rationals.cast line i) (c i)) :=
  (pressSum_eq_some_iff lineFit rationals lineY _).mp line_press.1

/-- Points already on the line `2 + 3x` leave no error. -/
theorem line_exact : pressSum lineFit (#v[2,5,11]).get = some 0 := by decide +kernel

theorem line_exact_spec : (∀ i, FullRank (without line i)) ∧
    mv line (beta line lineFit.inv.matrix (#v[2,5,11]).get) = (#v[2,5,11]).get :=
  (pressSum_eq_zero_iff lineFit _).mp line_exact

/-- Run 2 alone measures the second coefficient, so its leverage is one. -/
private def lone : Mat 3 2 Rat := fun i => (#v[(#v[1,0]).get, (#v[1,0]).get, (#v[0,1]).get]).get i
private def loneFit : CertifiedDesign lone :=
  ⟨⟨2, fun i => (#v[(#v[1,0]).get, (#v[0,2]).get]).get i⟩, by decide +kernel⟩
private def loneY : Vec 3 Rat := (#v[0,2,5]).get
private def unguarded (y : Vec 3 Rat) : Rat :=
  total fun i => looError loneFit y (loneFit.coefficients y) i *
    looError loneFit y (loneFit.coefficients y) i

theorem lone_leverage :
    ∀ i, leverage loneFit.inv.matrix (lone i) = (#v[1/2,1/2,1]).get i := by decide +kernel

/-- Without the leverage test both sums look valid, and the second claims a perfect prediction. -/
theorem lone_refused : pressSum loneFit loneY = none ∧ unguarded loneY = 8 ∧
    pressSum loneFit (#v[1,1,5]).get = none ∧ unguarded (#v[1,1,5]).get = 0 := by decide +kernel

theorem lone_witness : mv lone (mv loneFit.inv.matrix (lone 2)) = unit 2 ∧
    mv (without lone 2) (mv loneFit.inv.matrix (lone 2)) = fun _ => 0 := by
  constructor <;> funext i <;> revert i <;> decide +kernel

theorem lone_not_isSome : ¬∀ i, FullRank (without (liftM rationals.cast lone) i) := by
  rw [← pressSum_isSome_iff loneFit rationals loneY]
  decide +kernel

/-- As many runs as coefficients: no run can be left out, though the fit is exact. -/
private def square : Mat 2 2 Rat := unit
private def squareFit : CertifiedDesign square :=
  ⟨⟨1, fun i j => if i = j then 1 else 0⟩, by decide +kernel⟩

theorem square_refused : pressSum squareFit (#v[3,4]).get = none ∧
    rss square (#v[3,4]).get (beta square squareFit.inv.matrix (#v[3,4]).get) = 0 := by
  decide +kernel

/-- With no coefficients every prediction is zero, and with no runs there is nothing to add. -/
private def empty (n : Nat) : Mat n 0 Rat := fun _ => Fin.elim0
private def emptyFit (n : Nat) : CertifiedDesign (empty n) :=
  ⟨⟨1, Fin.elim0⟩, (gramCheck_iff _ _).mpr ⟨by decide, fun i => i.elim0⟩⟩

theorem empty_press : pressSum (emptyFit 2) (#v[3,4]).get = some 25 ∧
    pressSum (emptyFit 0) Fin.elim0 = some 0 := by decide +kernel

/-- One run with one coefficient cannot be left out. -/
theorem single_refused : pressSum
    (⟨⟨4, fun _ _ => 1⟩, by decide +kernel⟩ :
      CertifiedDesign (fun (_ : Fin 1) (_ : Fin 1) => (2 : Rat)))
    (fun _ => 7) = none := by decide +kernel

/-- Neither a wrong inverse nor a dependent design can be certified. -/
theorem uncertified : gramCheck line ⟨14, fun _ _ => 1⟩ = false ∧
    ¬Nonempty (CertifiedDesign (fun (_ : Fin 3) (_ : Fin 2) => (1 : Rat))) := by
  refine ⟨by decide +kernel, fun ⟨D⟩ => ?_⟩
  have same := injective D.inverse (b := (#v[1,0]).get) (c := (#v[0,1]).get)
    (by funext i; revert i; decide +kernel)
  exact absurd (congrFun same 0) (by decide +kernel)

#print axioms pressSum_isSome_iff
#print axioms pressSum_eq_some_iff
#print axioms refusal_meaning

open Lean in
run_elab do
  for decl in [``fullRank_iff, ``Refit.fullRank, ``retains_iff, ``rank_witness,
      ``left_out_arbitrary, ``CertifiedDesign.inverse, ``CertifiedDesign.get_coefficients,
      ``CertifiedDesign.retains_iff, ``pressSum_isSome_iff, ``looError_eq, ``pressSum_eq_some_iff,
      ``pressSum_eq_none_iff, ``refusal_meaning, ``pressSum_eq_zero_iff, ``line_press,
      ``line_refits, ``line_spec, ``line_exact, ``line_exact_spec, ``lone_leverage, ``lone_refused,
      ``lone_witness, ``lone_not_isSome, ``square_refused, ``empty_press, ``single_refused,
      ``uncertified] do
    for ax in ← collectAxioms decl do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{decl} depends on unexpected axiom {ax}"
