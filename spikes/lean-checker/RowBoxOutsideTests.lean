import Lean
import RowBoxOutside

open Lean.Grind Std Spike Spike.Linear

/-! Two rows `(1,0)`, `(1,1)` with inverse Gram matrix `[1 -1; -1 2]`: the leverage of `(x, y)` is
`x² − 2xy + 2y²`, and both training rows have leverage one. -/

private def rows : Mat 2 2 Rat := fun i => (#v[#v[1,0], #v[1,1]][i]).get
private def inverse : Inverse 2 := ⟨1, fun i j => #v[#v[1,-1], #v[-1,2]][i][j]⟩
private def lower (a b r t : Rat) : Rat := rowBoxLower inverse.matrix #v[a,b].get #v[r,t].get
private def beyond (a b r t s : Rat) : Bool := rowBoxBeyond rows inverse #v[a,b].get #v[r,t].get s
private def within (a b r t s : Rat) : Bool := rowBoxWithin rows inverse #v[a,b].get #v[r,t].get s

-- `h(4, 2) = 8` and `Hc = (2, 0)`; `h(2, 4) = 20` and `Hc = (-2, 6)`, so both signs are covered.
#guard lower 4 2 1 1 = 4
#guard lower 2 4 1 1 = 4
#guard lower (-2) (-4) 1 1 = 4
#guard lower 2 4 0 0 = 20
-- The bound is conservative: the smallest corner leverage of the first box is 5.
#guard [(5,3), (5,1), (3,3), (3,1)].map (fun (a, b) => lower a b 0 0) = [13, 17, 9, 5]

-- Equality with the limit is refused, and any smaller slack or radius is accepted.
#guard !beyond 4 2 1 1 3
#guard beyond 4 2 1 1 (3 - 1/10^30)
#guard !beyond 4 2 (7/4) 0 0
#guard beyond 4 2 (7/4 - 1/10^30) 0 0
#guard !beyond 4 2 (7/4 + 1/10^30) 0 0

-- Zero width compares the exact leverage, and a training row is never beyond.
#guard [(1, 0), (1, 1), (-1, -1), (1, 1/2), (0, 0)].all fun (a, b) => !beyond a b 0 0 0
#guard beyond 1 (1 + 1/10^30) 0 0 0
#guard beyond 1 (-1/10^30) 0 0 0
#guard !beyond 4 3 0 0 9
#guard beyond 4 3 0 0 (9 - 1/10^30)

-- A box that meets the limit is decided by neither test.
#guard !beyond 1 1 (1/2) (1/2) 0 && !within 1 1 (1/2) (1/2) 0
#guard !beyond 4 2 100 100 0 && !within 4 2 100 100 0

-- Negative radii and negative slack decide nothing, even around a row that is far beyond.
#guard beyond 40 20 0 0 0
#guard !beyond 40 20 (-1/10^30) 0 0
#guard !beyond 40 20 0 (-1/10^30) 0
#guard !beyond 40 20 0 0 (-1/10^30)

-- Every training row counts, wherever the largest is: the leverages of 3 and 4 over the rows `(3)`,
-- `(4)` are 9/25 and 16/25, and the bound for `5 ± r` is `(25 − 10r)/25`.
#guard [#v[3,4], #v[4,3]].all fun X =>
  let test r := rowBoxBeyond (fun (i : Fin 2) _ => X[i]) ⟨25, fun _ _ => 1⟩ (fun _ : Fin 1 => 5) (fun _ => r) 0
  test (9/10 - 1/10^30) && !test (9/10)

-- Every changed entry of the inverse, a changed scale and a changed design are refused.
private def far (X : Mat 2 2 Rat) (D : Inverse 2) : Bool :=
  rowBoxBeyond X D #v[1000,-1000].get (fun _ => 0) 0
#guard far rows inverse
#guard far rows ⟨3, fun i j => 3 * inverse.C i j⟩
#guard (List.finRange 2).all fun i => (List.finRange 2).all fun j =>
  !far rows ⟨1, fun a b => if a = i ∧ b = j then 7 else inverse.C a b⟩ &&
  !far (fun a b => if a = i ∧ b = j then 7 else rows a b) inverse
#guard [0, -1, 2].all fun d => !far rows ⟨d, inverse.C⟩
#guard !far rows ⟨-1, fun i j => -inverse.C i j⟩
#guard !far (fun _ _ => 1) ⟨1, fun _ _ => 1⟩

-- Without columns every leverage is zero, so nothing lies beyond, with or without training rows.
#guard !rowBoxBeyond (n := 0) (p := 0) nofun ⟨1, nofun⟩ nofun nofun 0
#guard !rowBoxBeyond (n := 1) (p := 0) (fun _ => nofun) ⟨1, nofun⟩ nofun nofun 0

theorem box_beyond : rowBoxBeyond rows inverse #v[4,2].get #v[1,1].get 2 := by decide +kernel

section Uses
variable {R : Type} [CommRing R] [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]
  [DecidableLE R]

/-- Every row of a box of positive width is beyond the limit, irrational rows included. -/
example (e : Embedding R) (B : Mat 2 2 R) (inv : RightInverse (liftM e.cast rows) B) (x : Vec 2 R)
    (hx : InRowBox e #v[4,2].get #v[1,1].get x) :
    (1 + e.cast 2) * maxLeverage e rows B < leverage B x :=
  (rowBoxBeyond_sound e _ _ _ _ _ box_beyond).2 B inv x hx

/-- An acceptance anywhere in the box is false. -/
example (e : Embedding R) (X : Mat n p Rat) (D : Inverse p) (c r : Vec p Rat) (s : Rat)
    (ok : rowBoxBeyond X D c r s) (B : Mat p p R) (inv : RightInverse (liftM e.cast X) B)
    (x : Vec p R) (hx : InRowBox e c r x) : ¬leverage B x ≤ (1 + e.cast s) * maxLeverage e X B :=
  not_le.mpr ((rowBoxBeyond_sound e X D c r s ok).2 B inv x hx)

end Uses

#print axioms rowBoxBeyond_sound

open Lean in
run_elab do
  for decl in [``rowBoxLower_sound, ``rowBoxLower_zero, ``rowBoxBeyond_iff, ``rowBoxBeyond_sound,
      ``rowBoxBeyond_not_within, ``rowBoxBeyond_zero, ``box_beyond] do
    for ax in ← collectAxioms decl do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{decl} depends on unexpected axiom {ax}"
