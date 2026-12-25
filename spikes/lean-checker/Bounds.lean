import Std

open Std Lean.Grind
namespace Spike

structure Point (α : Type) where
  a : α
  b : α
  c : α
  deriving DecidableEq

def Point.map (f : α → β) (x : Point α) : Point β := ⟨f x.a, f x.b, f x.c⟩

structure Interval where
  lo : Rat
  hi : Rat
  deriving DecidableEq

abbrev Box := Point Interval

structure Poly where
  k : Rat
  a : Rat
  b : Rat
  c : Rat
  ab : Rat
  ac : Rat
  bc : Rat
  aa : Rat
  bb : Rat
  cc : Rat
  deriving DecidableEq

variable {R : Type} [CommRing R] [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

structure Embedding (R : Type) [CommRing R] [LE R] [LT R] where
  cast : Rat → R
  zero : cast 0 = 0
  one : cast 1 = 1
  add : ∀ a b, cast (a + b) = cast a + cast b
  sub : ∀ a b, cast (a - b) = cast a - cast b
  mul : ∀ a b, cast (a * b) = cast a * cast b
  le : ∀ {a b}, a ≤ b → cast a ≤ cast b
  lt : ∀ {a b}, a < b → cast a < cast b

def rationals : Embedding Rat :=
  ⟨id, rfl, rfl, fun _ _ => rfl, fun _ _ => rfl, fun _ _ => rfl, id, id⟩

def Inside (f : Rat → R) (b : Box) (x : Point R) : Prop :=
  (f b.a.lo ≤ x.a ∧ x.a ≤ f b.a.hi) ∧ (f b.b.lo ≤ x.b ∧ x.b ≤ f b.b.hi) ∧
  (f b.c.lo ≤ x.c ∧ x.c ≤ f b.c.hi)

def mixed (p : Poly) (f : Rat → R) (x : Point R) : R :=
  f p.k + f p.a*x.a + f p.b*x.b + f p.c*x.c +
    f p.ab*x.a*x.b + f p.ac*x.a*x.c + f p.bc*x.b*x.c

def score (p : Poly) (f : Rat → R) (x : Point R) : R :=
  mixed p f x + f p.aa*x.a*x.a + f p.bb*x.b*x.b + f p.cc*x.c*x.c

variable (e : Embedding R)

omit [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R] in
theorem cast_score (p : Poly) (w : Point Rat) :
    e.cast (score p id w) = score p e.cast (w.map e.cast) := by
  simp only [score, mixed, Point.map, id, e.add, e.mul]

-- For a concave square any tangent is safe. For a convex square use the secant.
private def line (q : Rat) (i : Interval) (center : Rat) : Rat × Rat :=
  if q ≤ 0 then (q * (center + center), 0 - q*center*center)
  else (q * (i.lo + i.hi), 0 - q*i.lo*i.hi)

private theorem line_bound (q : Rat) (i : Interval) (c : Rat) (x : R)
    (hx : e.cast i.lo ≤ x ∧ x ≤ e.cast i.hi) :
    e.cast q*x*x ≤ e.cast (line q i c).1*x + e.cast (line q i c).2 := by
  unfold line
  split
  · rename_i h
    have hq := e.le h
    rw [e.zero] at hq
    have sq : 0 ≤ (x - e.cast c)*(x - e.cast c) := by
      rcases IsLinearOrder.le_total 0 (x - e.cast c) with ht | ht
      · exact OrderedRing.mul_nonneg ht ht
      · exact OrderedRing.mul_nonneg_of_nonpos_of_nonpos ht ht
    have := OrderedRing.mul_nonpos_of_nonpos_of_nonneg hq sq
    simp only [e.mul, e.add, e.sub, e.zero]
    grind
  · rename_i h
    have hq := e.le (le_of_lt (not_le.mp h))
    rw [e.zero] at hq
    have hl : 0 ≤ x - e.cast i.lo := by grind
    have hu : x - e.cast i.hi ≤ 0 := by grind
    have := OrderedRing.mul_nonpos_of_nonneg_of_nonpos (OrderedRing.mul_nonneg hq hl) hu
    simp only [e.mul, e.add, e.sub, e.zero]
    grind

private def plane (p : Poly) (b : Box) (c : Point Rat) : Poly :=
  let a := line p.aa b.a c.a
  let d := line p.bb b.b c.b
  let z := line p.cc b.c c.c
  { p with k := p.k + a.2 + d.2 + z.2, a := p.a + a.1, b := p.b + d.1, c := p.c + z.1 }

private theorem dominates (p : Poly) (b : Box) (c : Point Rat) (x : Point R)
    (hx : Inside e.cast b x) : score p e.cast x ≤ mixed (plane p b c) e.cast x := by
  have ha := line_bound e p.aa b.a c.a x.a hx.1
  have hb := line_bound e p.bb b.b c.b x.b hx.2.1
  have hc := line_bound e p.cc b.c c.c x.c hx.2.2
  simp only [score, mixed, plane, e.add]
  grind

private def both (i : Interval) (test : Rat → Bool) := test i.lo && test i.hi

private theorem along (i : Interval) (x slope cap : R) (g : R → R) {test : Rat → Bool}
    (hx : e.cast i.lo ≤ x ∧ x ≤ e.cast i.hi) (ht : both i test)
    (linear : ∀ u v, g u - g v = slope * (u - v))
    (ends : ∀ t, test t → g (e.cast t) ≤ cap) : g x ≤ cap := by
  simp only [both, Bool.and_eq_true] at ht
  rcases IsLinearOrder.le_total 0 slope with hs | hs
  · have := OrderedRing.mul_le_mul_of_nonneg_left hx.2 hs
    have := ends i.hi ht.2
    have := linear x (e.cast i.hi)
    grind
  · have := OrderedRing.mul_le_mul_of_nonpos_left hx.1 hs
    have := ends i.lo ht.1
    have := linear x (e.cast i.lo)
    grind

def leaf (p : Poly) (b : Box) (center : Point Rat) (cap : Rat) : Bool :=
  let u := plane p b center
  both b.a fun a => both b.b fun y => both b.c fun z =>
    decide (mixed u id ⟨a, y, z⟩ ≤ cap)

theorem leaf_sound (p : Poly) (b : Box) (center : Point Rat) (cap : Rat)
    (ok : leaf p b center cap) (x : Point R) (hx : Inside e.cast b x) :
    score p e.cast x ≤ e.cast cap := by
  apply le_trans (dominates e p b center x hx)
  let u := plane p b center
  let f := e.cast
  simp only [leaf] at ok
  refine along e b.a x.a (f u.a + f u.ab*x.b + f u.ac*x.c) (f cap)
    (fun a => mixed u f ⟨a, x.b, x.c⟩) hx.1 ok ?_ ?_
  · simp only [mixed]
    grind
  intro a ha
  refine along e b.b x.b (f u.b + f u.ab*f a + f u.bc*x.c) (f cap)
    (fun y => mixed u f ⟨f a, y, x.c⟩) hx.2.1 ha ?_ ?_
  · simp only [mixed]
    grind
  intro y hy
  refine along e b.c x.c (f u.c + f u.ac*f a + f u.bc*f y) (f cap)
    (fun z => mixed u f ⟨f a, f y, z⟩) hx.2.2 hy ?_ ?_
  · simp only [mixed]
    grind
  intro z hz
  have h := e.le (of_decide_eq_true hz)
  simpa only [f, u, mixed, id, e.add, e.mul] using h

end Spike
