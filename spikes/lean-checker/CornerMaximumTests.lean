import Lean
import CornerMaximum

open Lean.Grind Std Spike Spike.Linear

/-! The rows `(1,0)`, `(1,1)`, `(1,3)` have leverages 10/14, 5/14 and 13/14, and `(x, y)` has
`(10x² − 8xy + 3y²)/14`. -/

private def pair (a b : Rat) : Vec 2 Rat := fun j => if j = 0 then a else b
private def rows : Mat 3 2 Rat := fun i => pair 1 #v[0,1,3][i]
private def inverse : Inverse 2 := ⟨14, fun i j => #v[#v[10,-4], #v[-4,3]][i][j]⟩
private def h (a b : Rat) := leverage inverse.matrix (pair a b)
private def box (a b c d s : Rat) := cornersWithin rows inverse (pair a b) (pair c d) s

#guard gramCheck rows inverse
#guard h 1 0 = 10/14 ∧ h 1 1 = 5/14 ∧ h 1 3 = 13/14

-- The four corner numbers name four different corners.
#guard (List.range 4).map (fun k => (corner (pair 1 2) (pair 3 4) (BitVec.ofNat 2 k)) 0) = [1,3,1,3]
#guard (List.range 4).map (fun k => (corner (pair 1 2) (pair 3 4) (BitVec.ofNat 2 k)) 1) = [2,2,4,4]

-- `1 × [-1/3, 3]` touches the limit 13/14 at both ends, and any wider interval crosses it.
#guard h 1 (-1/3) = 13/14
#guard box 1 (-1/3) 1 3 0
#guard !box 1 (-1/3) 1 (301/100) 0 && !box 1 (-34/100) 1 3 0
-- On `[1/2, 1] × [0, 5/2]` the largest corner has 11.25/14. The interval bound is 13.75/14, which
-- leaves the box undecided.
#guard box (1/2) 0 1 (5/2) 0
#guard rowBoxBound inverse.matrix (pair (3/4) (5/4)) (pair (1/4) (5/4)) = 1375/1400
#guard !rowBoxWithin rows inverse (pair (3/4) (5/4)) (pair (1/4) (5/4)) 0

-- Slack moves the limit exactly: `h(1,4) = 26/14` needs `s = 1`.
#guard box 1 0 1 4 1 && !box 1 0 1 4 (99/100)

-- The center passes and so do three corners; the fourth, `(7/5, -1)`, does not.
#guard h (19/20) 0 ≤ 13/14 ∧ h (1/2) (-1) ≤ 13/14 ∧ h (1/2) 1 ≤ 13/14 ∧ h (7/5) 1 ≤ 13/14
#guard 13/14 < h (7/5) (-1) && !box (1/2) (-1) (7/5) 1 0

-- Refused inputs: reversed endpoints, negative slack and a wrong inverse.
#guard !box 1 1 1 0 0 && !box 1 0 1 1 (-1/100)
#guard !cornersWithin rows ⟨14, fun i j => #v[#v[10,-4], #v[-4,4]][i][j]⟩ (pair 1 0) (pair 1 1) 0

-- Around `(3, 1)` with radius 1 the slope 26/14 in the first coordinate exceeds the reach 4/14, so
-- its upper end is best. The slope -9/14 in the second is under -4/14, so its lower end is best.
#guard mv inverse.matrix (pair 3 1) 0 = 26/14 ∧ mv inverse.matrix (pair 3 1) 1 = -9/14
#guard dot (put (pair 1 1) 0 0) (fun j => Spike.Linear.abs (inverse.matrix 0 j)) = 4/14
#guard h 2 0 ≤ h 4 0 ∧ h 2 2 ≤ h 4 2 ∧ h 2 2 ≤ h 2 0 ∧ h 4 2 ≤ h 4 0

-- Without an inverse of a Gram matrix the claim is false: `-x²` on `[-1, 1]` is largest inside.
#guard
  let B : Mat 1 1 Rat := fun _ _ => -1
  leverage B (fun _ => 0) = 0 ∧ leverage B (fun _ => -1) = -1 ∧ leverage B (fun _ => 1) = -1

/-- The decision covers irrational rows of the box in any ordered extension. -/
example {R : Type} [CommRing R] [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]
    [DecidableLE R] (e : Embedding R) (B : Mat 2 2 R) (inv : RightInverse (liftM e.cast rows) B)
    (x : Vec 2 R) (hx : Between (liftV e.cast (pair 1 (-1/3))) (liftV e.cast (pair 1 3)) x) :
    leverage B x ≤ (1 + e.cast 0) * maxLeverage e rows B :=
  (cornersWithin_exact e rows inverse _ _ 0 (by decide +kernel) (by decide) (by decide +kernel)
    (by decide) inv).mp (by decide +kernel) x hx

#print axioms corner_maximum
#print axioms cornersWithin_exact

open Lean in
run_elab do
  for decl in [``leverage_put, ``leverage_put_max, ``corner_maximum, ``corners_within_iff,
      ``branch_iff, ``upper_end, ``lower_end, ``settle_upper, ``settle_lower,
      ``isCorner_iff, ``cornersWithin_iff,
      ``cornersWithin_exact, ``cornersWithin_beyond] do
    for ax in ← collectAxioms decl do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{decl} depends on unexpected axiom {ax}"
