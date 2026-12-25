import Lean
import RowBox

open Lean.Grind Std Spike Spike.Linear

/-! Two rows `(1,0)`, `(1,1)` with inverse Gram matrix `[1 -1; -1 2]`: the leverage of `(x, y)` is
`x² − 2xy + 2y²`, and both training rows have leverage one. -/

private def rows : Mat 2 2 Rat := fun i => (#v[#v[1,0], #v[1,1]][i]).get
private def inverse : Inverse 2 := ⟨1, fun i j => #v[#v[1,-1], #v[-1,2]][i][j]⟩
private def bound (a b r t : Rat) : Rat := rowBoxBound inverse.matrix #v[a,b].get #v[r,t].get
private def within (a b r t s : Rat) : Bool := rowBoxWithin rows inverse #v[a,b].get #v[r,t].get s

-- `h(1, 1/2) = 1/2`, `Hc = (1/2, 0)`, so the terms are 1/2 + 1/4 + 13/16. The corner `(5/4, 0)`
-- attains the sum, and dropping either absolute value would give 17/16.
#guard bound 1 (1/2) (1/4) (1/2) = 25/16
#guard bound (-1) (-1/2) (1/4) (1/2) = 25/16
#guard bound (5/4) 0 0 0 = 25/16
-- `h(3, 2) = 5` and `Hc = (1, 1)`: the bound is 14 while the largest corner leverage is 10.
#guard bound 3 2 1 1 = 14
#guard [(4,3), (4,1), (2,3), (2,1)].map (fun (a, b) => bound a b 0 0) = [10, 10, 10, 2]

-- The segment between the training rows touches the limit, and any larger radius needs slack.
#guard within 1 (1/2) 0 (1/2) 0
#guard !within 1 (1/2) 0 (1/2 + 1/10^30) 0
#guard within 1 (1/2) (1/4) (1/2) (9/16)
#guard !within 1 (1/2) (1/4) (1/2) (9/16 - 1/10^30)
-- The bound is conservative: slack 9 covers every corner of this box, and the test needs 13.
#guard !within 3 2 1 1 9
#guard !within 3 2 1 1 (13 - 1/10^30)
#guard within 3 2 1 1 13

-- Zero width compares the exact leverage, including on the boundary.
#guard [(1, 0), (1, 1), (-1, -1), (1, 1/2), (0, 0)].all fun (a, b) => within a b 0 0 0
#guard !within 1 (1 + 1/10^30) 0 0 0
#guard !within 1 (-1/10^30) 0 0 0
#guard within 4 3 0 0 9
#guard !within 4 3 0 0 (9 - 1/10^30)

-- Negative radii and negative slack decide nothing, even around a row that passes.
#guard !within 1 (1/2) (-1) 0 0
#guard !within 1 (1/2) 0 (-1/10^30) 0
#guard !within 1 (1/2) 0 0 (-1/10^30)

-- The training rows are compared by their maximum, wherever it is: the leverages of 3 and 4 over
-- the rows `(3)`, `(4)` are 9/25 and 16/25.
#guard [#v[3,4], #v[4,3]].all fun X =>
  let test r := rowBoxWithin (fun (i : Fin 2) _ => X[i]) ⟨25, fun _ _ => 1⟩ (fun _ : Fin 1 => 3) (fun _ => r) 0
  test 1 && !test (1 + 1/10^30)

-- Every changed entry of the inverse, a changed scale and a changed design are refused.
private def easy (X : Mat 2 2 Rat) (D : Inverse 2) : Bool :=
  rowBoxWithin X D (fun _ => 0) (fun _ => 0) 1000
#guard easy rows inverse
#guard easy rows ⟨3, fun i j => 3 * inverse.C i j⟩
#guard (List.finRange 2).all fun i => (List.finRange 2).all fun j =>
  !easy rows ⟨1, fun a b => if a = i ∧ b = j then 7 else inverse.C a b⟩ &&
  !easy (fun a b => if a = i ∧ b = j then 7 else rows a b) inverse
#guard [0, -1, 2].all fun d => !easy rows ⟨d, inverse.C⟩
#guard !easy rows ⟨-1, fun i j => -inverse.C i j⟩
#guard !easy rows ⟨0, fun _ _ => 0⟩
#guard !easy (fun _ _ => 1) ⟨1, fun _ _ => 1⟩

-- A design without rows has no training leverage to compare with; one without columns has only zeros.
#guard !rowBoxWithin (n := 0) (p := 0) nofun ⟨1, nofun⟩ nofun nofun 0
#guard rowBoxWithin (n := 1) (p := 0) (fun _ => nofun) ⟨1, nofun⟩ nofun nofun 0

/-- Three coefficients: an intercept and two factors at `±1`, with leverage `(1 + a² + b²)/4`. -/
private def corners : Mat 4 3 Rat := fun i => (#v[#v[1,-1,-1], #v[1,1,-1], #v[1,-1,1], #v[1,1,1]][i]).get
private def quarter : Inverse 3 := ⟨4, fun i j => if i = j then 1 else 0⟩

theorem square_within : rowBoxWithin corners quarter #v[1,0,0].get #v[0,1,1].get 0 := by decide +kernel
#guard !rowBoxWithin corners quarter #v[1,0,0].get #v[0,1,(1 + 1/10^30 : Rat)].get 0

section Uses
variable {R : Type} [CommRing R] [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]
  [DecidableLE R]

/-- The whole coded square lies in the region at zero slack, irrational points included. -/
example (e : Embedding R) (B : Mat 3 3 R) (inv : RightInverse (liftM e.cast corners) B) (a b : R)
    (ha : -1 ≤ a ∧ a ≤ 1) (hb : -1 ≤ b ∧ b ≤ 1) :
    leverage B #v[1,a,b].get ≤ maxLeverage e corners B := by
  have unit {t : R} (h : -1 ≤ t ∧ t ≤ 1) : Spike.Linear.abs (t - e.cast 0) ≤ e.cast 1 := by
    rw [e.zero, e.one, Spike.Linear.abs]
    split <;> grind
  have all := (rowBoxWithin_sound e _ _ _ _ _ square_within).2 B inv #v[1,a,b].get fun
    | 0 => by
      change Spike.Linear.abs (1 - e.cast 1) ≤ e.cast 0
      rw [e.zero, e.one, Spike.Linear.abs]
      split <;> grind
    | 1 => unit ha
    | 2 => unit hb
  rw [e.zero] at all
  grind

/-- At zero width a refusal is a proof that the row lies beyond the limit. -/
example (e : Embedding R) (X : Mat (n+1) p Rat) (D : Inverse p) (c : Vec p Rat) (s : Rat)
    (ok : gramCheck X D) (hs : 0 ≤ s) (no : rowBoxWithin X D c (fun _ => 0) s = false)
    (B : Mat p p R) (inv : RightInverse (liftM e.cast X) B) :
    (1 + e.cast s) * maxLeverage e X B < leverage B (liftV e.cast c) :=
  not_le.mp fun le => by
    simp [(rowBoxWithin_zero e X D c s ok hs (Nat.succ_pos n) inv).mpr le] at no

end Uses

#print axioms rowBoxWithin_sound

open Lean in
run_elab do
  for decl in [``rowBoxBound_sound, ``rowBoxBound_zero, ``rowBoxWithin_iff, ``rowBoxWithin_row,
      ``rowBoxWithin_sound, ``rowBoxWithin_zero, ``leverage_unique, ``square_within] do
    for ax in ← collectAxioms decl do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{decl} depends on unexpected axiom {ax}"
