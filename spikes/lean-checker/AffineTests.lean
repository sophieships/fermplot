import Lean
import AffineBounds

open Spike.Linear Spike.Affine

private def cc (a b : Rat) : Range Rat := closed id ⟨a, b⟩
private def co (a b : Rat) : Range Rat := ⟨⟨a, true⟩, ⟨b, false⟩⟩
private def oc (a b : Rat) : Range Rat := ⟨⟨a, false⟩, ⟨b, true⟩⟩
private def oo (a b : Rat) : Range Rat := ⟨⟨a, false⟩, ⟨b, false⟩⟩
private def box2 (r s : Range Rat) : Vec 2 (Range Rat) := fun i => if i = 0 then r else s
private def x (w : Rat) : Term 2 Rat := ⟨0, w⟩
private def y (w : Rat) : Term 2 Rat := ⟨1, w⟩

-- A repeated source cancels before its ends are read. Separate sources do not.
#guard image 0 [x 1, x (-1)] (box2 (cc 0 1) (cc 0 1)) = cc 0 0
#guard image 0 [x 1, y (-1)] (box2 (cc 0 1) (cc 0 1)) = cc (-1) 1
#guard image 5 [x 1, y 2, x (-1)] (box2 (oo 0 1) (cc 0 1)) = cc 5 7
#guard image 0 [x 3, y 1, x (-2)] (box2 (cc 0 1) (cc 0 1)) = cc 0 2
#guard image 0 [x 1, x (-3)] (box2 (co 0 1) (cc 0 1)) = oc (-2) 0
#guard image 7 [] (box2 (oo 0 1) (oo 0 1)) = cc 7 7

-- One open end with weight opens that end of the sum, and only that end.
#guard image 0 [x 1, y 1] (box2 (oc 0 1) (co 0 2)) = oo 0 3
#guard image 0 [x 2, y (-1)] (box2 (co 0 1) (oc 0 1)) = co (-1) 2
#guard image 0 [x (1/2), y (-1/3)] (box2 (cc 0 1) (oo 0 1)) = oo (-1/3) (1/2)

-- Weights and ranges of both signs.
#guard image 1 [x 2, y (-3)] (box2 (cc (-1) 2) (cc (-3) 1)) = cc (-4) 14
#guard image 0 [x (-1)] (box2 (co (-1) 2) (cc 0 0)) = oc (-2) 1

#guard (cc 0 0).ok && (oo 0 1).ok
#guard !(co 0 0).ok && !(oo 0 0).ok && !(cc 1 0).ok

#guard quotient (cc 1 2) (cc 4 5) = some (cc (1/5) (1/2))
#guard quotient (cc (-1) 2) (cc 4 5) = some (cc (-1/4) (1/2))
#guard quotient (cc (-2) (-1)) (cc 4 5) = some (cc (-1/2) (-1/5))
#guard quotient (cc 1 2) (cc (-5) (-4)) = some (cc (-1/2) (-1/5))
#guard quotient (cc (-1) 2) (oc 4 5) = some (oo (-1/4) (1/2))
#guard quotient (cc 1 2) (co 4 5) = some (oc (1/5) (1/2))
-- A closed zero numerator reaches zero although the denominator is open at both ends.
#guard quotient (cc 0 1) (oo 1 2) = some (co 0 1)
#guard quotient (oc 0 1) (cc 1 2) = some (oc 0 1)
#guard quotient (cc 0 0) (oo 1 2) = some (cc 0 0)
#guard quotient (cc 1 2) (cc 0 1) = none
#guard quotient (cc 1 2) (oc 0 1) = none
#guard quotient (cc 1 2) (co (-1) 0) = none
#guard quotient (cc 1 2) (cc (-1) 1) = none

/-! An oracle that never collects weights. An affine sum, or a ratio that is monotone in each
part, has its extremes among the ends; the midpoint stands for a source that has no effect. -/

private def picks (r : Range Rat) : List Rat :=
  [r.lo.val, r.hi.val, (r.lo.val + r.hi.val) / 2]

private def agrees (found : Range Rat) (points : List (Rat × Bool)) : Bool :=
  points.all (fun p => found.lo.val ≤ p.1 && p.1 ≤ found.hi.val) &&
  [found.lo, found.hi].all fun e =>
    points.any (·.1 = e.val) && e.shut = points.any fun p => p.1 = e.val && p.2

private def sums (ts : List (Term 3 Rat)) (b : Vec 3 (Range Rat)) : List (Rat × Bool) :=
  (picks (b 0)).flatMap fun p => (picks (b 1)).flatMap fun q => (picks (b 2)).map fun r =>
    let v : Vec 3 Rat := fun i => if i = 0 then p else if i = 1 then q else r
    (1 + eval ts v, decide (∀ i, (b i).Has (v i)))

private def mixed3 : Vec 3 (Range Rat) := fun i =>
  if i = 0 then co (-1) 2 else if i = 1 then oo (1/2) 3 else oc (-2) 0

private def weights : List (List (Term 3 Rat)) :=
  [-1, 0, 2].flatMap fun a => [-1, 0, 1].flatMap fun b => [-2, 0, 1].flatMap fun c =>
    [-1, 0, 1/2].flatMap fun d => [-1, 1].map fun e =>
      [⟨0, a⟩, ⟨1, b⟩, ⟨0, c⟩, ⟨2, d⟩, ⟨1, e⟩]

#guard weights.length = 162
#guard weights.all fun ts => agrees (image 1 ts mixed3) (sums ts mixed3)

private def ranges (ends : List (Rat × Rat)) : List (Range Rat) :=
  ends.flatMap fun (a, b) => [cc a b, co a b, oc a b, oo a b]

private def tops := cc 0 0 :: ranges [(-2, -1), (-2, 0), (-1, 2), (0, 3), (1, 2)]
private def bottoms := cc 2 2 :: ranges [(1, 2), (1/2, 3), (-3, -1)]

#guard tops.all fun r => bottoms.all fun d => (quotient r d).any fun q =>
  agrees q ((picks r).flatMap fun a => (picks d).map fun c =>
    (a / c, decide (r.Has a) && decide (d.Has c)))

-- The oracle refuses a wrong end, a wrong flag and an end that is too wide.
#guard agrees (co 0 1) [(0, true), (1, false)]
#guard !agrees (cc 0 1) [(0, true), (1, false)]
#guard !agrees (oo 0 1) [(0, true), (1, false)]
#guard !agrees (co 0 2) [(0, true), (1, false)]
#guard !agrees (co 0 (1/2)) [(0, true), (1, false)]

-- Moving one source at a time gives the same ends, and repeated sources move together.
#guard weights.all fun ts =>
  let base := 1 + eval ts fun i => (mixed3 i).lo.val
  let ds := [0, 1, 2].map (delta ts mixed3)
  (image 1 ts mixed3).lo.val = base + (ds.filter (· < 0)).sum &&
  (image 1 ts mixed3).hi.val = base + (ds.filter (0 < ·)).sum

-- The theorems apply to the same rational definitions that the guards run.
example (v : Rat) :
    (∃ p, Box (box2 (oo 0 1) (cc 0 1)) p ∧ 5 + eval [x 1, y 2, x (-1)] p = v) ↔
      (cc 5 7).Has v := by
  obtain ⟨p, hp⟩ := (box_iff (box2 (oo 0 1) (cc 0 1))).mp (by decide +kernel)
  have h : image 5 [x 1, y 2, x (-1)] (box2 (oo 0 1) (cc 0 1)) = cc 5 7 := by decide +kernel
  rw [image_iff _ _ hp, h]

example (v : Rat) : (∃ p q, (cc (-1) 2).Has p ∧ (oc 4 5).Has q ∧ p / q = v) ↔
    (oo (-1/4) (1/2)).Has v :=
  quotient_iff (by decide +kernel) (by decide +kernel) (by decide +kernel) v

open Lean in
run_elab do
  for thm in [``eval_collect, ``lows_below, ``lows_attained, ``lows_approached, ``span_iff,
              ``image_iff, ``delta_eq, ``image_deltas, ``closed_has, ``ok_iff, ``box_iff,
              ``quotient_iff, ``ratio_iff] do
    for ax in ← collectAxioms thm do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{thm} depends on unexpected axiom {ax}"
