import BoxModel

/-! Factorial coding of a three-factor central composite design.

`factorialBasis` decodes the layout from the settings alone and codes each factor by its
factorial levels: `lo` is their midpoint and `hi` is half their distance. `Composite` states the
layout without reference to the decoder, and `factorialBasis_iff` proves that the two agree.
Symmetry is exact, and settings are compared as rational values. -/

open Std Lean.Grind
namespace Spike.Linear
namespace Factorial

/-- The center of one factor and its half spans to the factorial and the axial levels. -/
structure Span where
  center : Rat
  inner : Rat
  outer : Rat
  deriving DecidableEq

def Span.levels (s : Span) : List Rat :=
  [s.center - s.outer, s.center - s.inner, s.center, s.center + s.inner, s.center + s.outer]

/-- `xs` takes exactly the levels of `s`: five of them, or three when `inner = outer`. -/
def Span.Fits (s : Span) (xs : List Rat) : Prop :=
  0 < s.inner ∧ s.inner ≤ s.outer ∧ ∀ x, x ∈ xs ↔ x ∈ s.levels

def Span.Factorial (s : Span) (x : Rat) : Prop := x = s.center - s.inner ∨ x = s.center + s.inner

def Span.basis (s : Span) : Interval := ⟨s.center, s.inner⟩

/-- Every factor is at a factorial level. -/
def Corner (s : Point Span) (p : Point Rat) : Prop :=
  s.a.Factorial p.a ∧ s.b.Factorial p.b ∧ s.c.Factorial p.c

def center (s : Point Span) : Point Rat := s.map Span.center

/-- The six settings with one factor at an outer level and the others at their centers. -/
def axial (s : Point Span) : List (Point Rat) :=
  let z := center s
  [{ z with a := z.a - s.a.outer }, { z with a := z.a + s.a.outer },
   { z with b := z.b - s.b.outer }, { z with b := z.b + s.b.outer },
   { z with c := z.c - s.c.outer }, { z with c := z.c + s.c.outer }]

/-- All axial settings, at least one corner, and nothing else except an optional center. -/
def Placed (points : List (Point Rat)) (s : Point Span) : Prop :=
  (∀ p ∈ axial s, p ∈ points) ∧ (∃ p ∈ points, Corner s p) ∧
    ∀ p ∈ points, p = center s ∨ p ∈ axial s ∨ Corner s p

instance (s : Span) (x : Rat) : Decidable (s.Factorial x) := by
  unfold Span.Factorial; infer_instance
instance (s : Point Span) (p : Point Rat) : Decidable (Corner s p) := by
  unfold Corner; infer_instance
instance (points : List (Point Rat)) (s : Point Span) : Decidable (Placed points s) := by
  unfold Placed; infer_instance

/-- A central composite design, with replicates and any nonempty set of corners. -/
structure Composite (points : List (Point Rat)) (s : Point Span) : Prop where
  a : s.a.Fits (points.map Point.a)
  b : s.b.Fits (points.map Point.b)
  c : s.c.Fits (points.map Point.c)
  placed : Placed points s

/-! ### Distinct levels in increasing order -/

def insert (x : Rat) : List Rat → List Rat
  | [] => [x]
  | y :: ys => if x < y then x :: y :: ys else if x = y then y :: ys else y :: insert x ys

def distinct (xs : List Rat) : List Rat := xs.foldr insert []

theorem mem_insert {x y : Rat} {ys : List Rat} : y ∈ insert x ys ↔ y = x ∨ y ∈ ys := by
  induction ys with
  | nil => simp [insert]
  | cons z zs ih => grind [insert]

theorem mem_distinct {x : Rat} {xs : List Rat} : x ∈ distinct xs ↔ x ∈ xs := by
  induction xs with
  | nil => simp [distinct]
  | cons y ys ih =>
    simp only [distinct, List.foldr_cons, mem_insert, List.mem_cons] at ih ⊢
    rw [ih]

theorem insert_sorted {x : Rat} {ys : List Rat} (h : ys.Pairwise (· < ·)) :
    (insert x ys).Pairwise (· < ·) := by
  induction ys with
  | nil => simp [insert]
  | cons z zs ih =>
    rw [List.pairwise_cons] at h
    simp only [insert]
    split
    · refine List.pairwise_cons.mpr ⟨fun w hw => ?_, List.pairwise_cons.mpr h⟩
      rcases List.mem_cons.mp hw with rfl | hw
      · assumption
      · have := h.1 w hw
        grind
    · split
      · exact List.pairwise_cons.mpr h
      · refine List.pairwise_cons.mpr ⟨fun w hw => ?_, ih h.2⟩
        rcases mem_insert.mp hw with rfl | hw
        · grind
        · exact h.1 w hw

theorem distinct_sorted (xs : List Rat) : (distinct xs).Pairwise (· < ·) := by
  induction xs with
  | nil => simp [distinct]
  | cons x xs ih => exact insert_sorted ih

/-- An increasing list is determined by its members. -/
theorem sorted_unique {xs ys : List Rat} (hx : xs.Pairwise (· < ·)) (hy : ys.Pairwise (· < ·))
    (h : ∀ x, x ∈ xs ↔ x ∈ ys) : xs = ys := by
  induction xs generalizing ys with
  | nil =>
    cases ys with
    | nil => rfl
    | cons y ys => simpa using h y
  | cons x xs ih =>
    cases ys with
    | nil => simpa using h x
    | cons y ys =>
      rw [List.pairwise_cons] at hx hy
      have hxy : x = y := by
        have h1 := (h x).mp (by simp)
        have h2 := (h y).mpr (by simp)
        simp only [List.mem_cons] at h1 h2
        grind
      subst hxy
      rw [ih hx.2 hy.2 fun z => ?_]
      have hz := h z
      simp only [List.mem_cons] at hz
      grind

/-! ### Decoding -/

/-- Three or five levels, symmetric about the middle one. -/
def span (xs : List Rat) : Option Span :=
  match distinct xs with
  | [l, m, h] => if l + h = 2*m then some ⟨m, h - m, h - m⟩ else none
  | [l, i, m, j, h] => if l + h = 2*m ∧ i + j = 2*m then some ⟨m, j - m, h - m⟩ else none
  | _ => none

theorem span_iff {xs : List Rat} {s : Span} : span xs = some s ↔ s.Fits xs := by
  have sorted := distinct_sorted xs
  have member := @mem_distinct (xs := xs)
  constructor
  · intro h
    unfold span at h
    split at h
    · rename_i l m r eq
      rw [eq] at sorted member
      split at h
      · cases h
        simp at sorted
        refine ⟨by dsimp only; grind, by dsimp only; grind, fun x => ?_⟩
        rw [← member]
        simp only [Span.levels, List.mem_cons]
        grind
      · contradiction
    · rename_i l i m j r eq
      rw [eq] at sorted member
      split at h
      · cases h
        simp at sorted
        refine ⟨by dsimp only; grind, by dsimp only; grind, fun x => ?_⟩
        rw [← member]
        simp only [Span.levels, List.mem_cons]
        grind
      · contradiction
    · contradiction
  · rintro ⟨pos, le, fits⟩
    obtain ⟨m, i, o⟩ := s
    simp only [Span.levels] at pos le fits
    by_cases eq : i = o
    · subst eq
      have := sorted_unique sorted (ys := [m - i, m, m + i]) (by simp; grind) fun x => by
        rw [member, fits]; simp only [List.mem_cons]; grind
      simp only [span, this]
      grind
    · have := sorted_unique sorted (ys := [m - o, m - i, m, m + i, m + o])
        (by simp; grind) fun x => by rw [member, fits]
      simp only [span, this]
      grind

def shape (points : List (Point Rat)) : Option (Point Span) := do
  let s : Point Span := ⟨← span (points.map Point.a), ← span (points.map Point.b),
    ← span (points.map Point.c)⟩
  guard (Placed points s)
  return s

theorem shape_iff {points : List (Point Rat)} {s : Point Span} :
    shape points = some s ↔ Composite points s := by
  constructor
  · intro h
    simp only [shape, bind, pure, Option.bind_eq_some_iff, guard] at h
    obtain ⟨a, ha, b, hb, c, hc, _, hp, hs⟩ := h
    cases hs
    refine ⟨span_iff.mp ha, span_iff.mp hb, span_iff.mp hc, ?_⟩
    split at hp
    · assumption
    · contradiction
  · rintro ⟨ha, hb, hc, hp⟩
    simp [shape, span_iff.mpr ha, span_iff.mpr hb, span_iff.mpr hc, guard, hp]

/-- The settings determine the center and both half spans of every factor. -/
theorem composite_unique {points : List (Point Rat)} {s t : Point Span}
    (hs : Composite points s) (ht : Composite points t) : s = t :=
  Option.some.inj ((shape_iff.mpr hs).symm.trans (shape_iff.mpr ht))

/-! ### Statements about a basis -/

/-- What a basis says about one factor: both factorial levels occur in the settings, and every
level is the center, a factorial level, or one of two levels at a common distance at least as
large, which occur too. -/
def Levels (points : List (Point Rat)) (f : Point Rat → Rat) (i : Interval) (outer : Rat) : Prop :=
  0 < i.hi ∧ i.hi ≤ outer ∧
    (∃ p ∈ points, f p = i.lo - i.hi) ∧ (∃ p ∈ points, f p = i.lo + i.hi) ∧
    (∃ p ∈ points, f p = i.lo - outer) ∧ (∃ p ∈ points, f p = i.lo + outer) ∧
    (∃ p ∈ points, f p = i.lo) ∧
    ∀ p ∈ points, f p = i.lo ∨ f p = i.lo - i.hi ∨ f p = i.lo + i.hi ∨
      f p = i.lo - outer ∨ f p = i.lo + outer

private theorem levels_of_fits {points : List (Point Rat)} {f : Point Rat → Rat} {s : Span}
    (h : s.Fits (points.map f)) : Levels points f s.basis s.outer := by
  obtain ⟨pos, le, fits⟩ := h
  simp only [List.mem_map, Span.levels] at fits
  refine ⟨pos, le, (fits _).mpr ?_, (fits _).mpr ?_, (fits _).mpr ?_, (fits _).mpr ?_,
    (fits _).mpr ?_, fun p hp => ?_⟩
  any_goals simp [Span.basis]
  have := (fits (f p)).mp ⟨p, hp, rfl⟩
  simp only [List.mem_cons, List.not_mem_nil, or_false] at this
  grind

/-- Coded coordinates in a basis. -/
def codeIn (b : Box) (p : Point Rat) : Point Rat :=
  ⟨(p.a - b.a.lo) / b.a.hi, (p.b - b.b.lo) / b.b.hi, (p.c - b.c.lo) / b.c.hi⟩

def Signed (x : Rat) : Prop := x = -1 ∨ x = 1

end Factorial

open Factorial

/-- The factorial midpoint and half span of each factor, or `none` for any other layout. -/
def factorialBasis (points : List (Point Rat)) : Option Box :=
  (shape points).map fun s => s.map Span.basis

theorem factorialBasis_iff {points : List (Point Rat)} {b : Box} :
    factorialBasis points = some b ↔ ∃ s, Composite points s ∧ s.map Span.basis = b := by
  simp only [factorialBasis, Option.map_eq_some_iff, shape_iff]

/-- The decoder refuses exactly the settings that form no central composite design. -/
theorem factorialBasis_none {points : List (Point Rat)} :
    factorialBasis points = none ↔ ∀ s, ¬Composite points s := by
  rw [factorialBasis, Option.map_eq_none_iff, Option.eq_none_iff_forall_ne_some]
  simp only [ne_eq, shape_iff]

theorem factorialBasis_pos {points : List (Point Rat)} {b : Box}
    (h : factorialBasis points = some b) : 0 < b.a.hi ∧ 0 < b.b.hi ∧ 0 < b.c.hi := by
  obtain ⟨s, hs, rfl⟩ := factorialBasis_iff.mp h
  exact ⟨hs.a.1, hs.b.1, hs.c.1⟩

/-- Order and replication of the settings do not matter. -/
theorem factorialBasis_congr {xs ys : List (Point Rat)} (h : ∀ p, p ∈ xs ↔ p ∈ ys) :
    factorialBasis xs = factorialBasis ys := by
  have same (s : Point Span) : Composite xs s ↔ Composite ys s := by
    constructor <;> rintro ⟨a, b, c, placed⟩ <;> constructor <;>
      simp only [Span.Fits, Placed, List.mem_map, h] at * <;> assumption
  apply Option.ext
  intro b
  simp only [factorialBasis_iff, same]

theorem factorialBasis_levels {points : List (Point Rat)} {b : Box}
    (h : factorialBasis points = some b) :
    ∃ outer : Point Rat, Levels points Point.a b.a outer.a ∧ Levels points Point.b b.b outer.b ∧
      Levels points Point.c b.c outer.c := by
  obtain ⟨s, hs, rfl⟩ := factorialBasis_iff.mp h
  exact ⟨s.map Span.outer, levels_of_fits hs.a, levels_of_fits hs.b, levels_of_fits hs.c⟩

/-- The coded design: corners at `±1`, axial settings at `±α` with `1 ≤ α`, and the center at 0. -/
theorem factorialBasis_coded {points : List (Point Rat)} {b : Box}
    (h : factorialBasis points = some b) :
    ∃ α : Point Rat, 1 ≤ α.a ∧ 1 ≤ α.b ∧ 1 ≤ α.c ∧
      let corner := fun x : Point Rat => Signed x.a ∧ Signed x.b ∧ Signed x.c
      let star : List (Point Rat) :=
        [⟨-α.a,0,0⟩, ⟨α.a,0,0⟩, ⟨0,-α.b,0⟩, ⟨0,α.b,0⟩, ⟨0,0,-α.c⟩, ⟨0,0,α.c⟩]
      (∀ x ∈ star, ∃ p ∈ points, codeIn b p = x) ∧ (∃ p ∈ points, corner (codeIn b p)) ∧
        ∀ p ∈ points, codeIn b p = ⟨0,0,0⟩ ∨ codeIn b p ∈ star ∨ corner (codeIn b p) := by
  obtain ⟨s, ⟨⟨a, a', _⟩, ⟨b, b', _⟩, ⟨c, c', _⟩, ax, ⟨q, hq, hc⟩, only⟩, rfl⟩ :=
    factorialBasis_iff.mp h
  have ratio {i o : Rat} (pos : 0 < i) (le : i ≤ o) : 1 ≤ o / i := by
    have := Rat.mul_le_mul_of_nonneg_right le (Rat.le_of_lt (Rat.inv_pos.mpr pos))
    rwa [Rat.mul_inv_cancel _ (by grind), ← Rat.div_def] at this
  have low {m i o : Rat} : (m - o - m) / i = -(o / i) := by grind
  have high {m i o : Rat} : (m + o - m) / i = o / i := by grind
  have mid {m i : Rat} : (m - m) / i = 0 := by grind
  have unit {t : Span} {x : Rat} (pos : 0 < t.inner) (hx : t.Factorial x) :
      Signed ((x - t.center) / t.inner) := by
    have one : t.inner / t.inner = 1 := by grind
    rcases hx with rfl | rfl
    · exact .inl (by rw [low, one])
    · exact .inr (by rw [high, one])
  have corner {p : Point Rat} (hp : Corner s p) : Signed (codeIn (s.map Span.basis) p).a ∧
      Signed (codeIn (s.map Span.basis) p).b ∧ Signed (codeIn (s.map Span.basis) p).c :=
    ⟨unit a hp.1, unit b hp.2.1, unit c hp.2.2⟩
  have star : (axial s).map (codeIn (s.map Span.basis)) =
      [⟨-(s.a.outer/s.a.inner),0,0⟩, ⟨s.a.outer/s.a.inner,0,0⟩,
       ⟨0,-(s.b.outer/s.b.inner),0⟩, ⟨0,s.b.outer/s.b.inner,0⟩,
       ⟨0,0,-(s.c.outer/s.c.inner)⟩, ⟨0,0,s.c.outer/s.c.inner⟩] := by
    simp only [axial, center, codeIn, Point.map, Span.basis, List.map_cons, List.map_nil,
      low, high, mid]
  refine ⟨⟨s.a.outer/s.a.inner, s.b.outer/s.b.inner, s.c.outer/s.c.inner⟩,
    ratio a a', ratio b b', ratio c c', ?_, ⟨q, hq, corner hc⟩, fun p hp => ?_⟩
  · intro x hx
    rw [← star, List.mem_map] at hx
    obtain ⟨p, hp, rfl⟩ := hx
    exact ⟨p, ax p hp, rfl⟩
  · rcases only p hp with rfl | hp | hp
    · exact .inl (by simp only [codeIn, center, Point.map, Span.basis, mid])
    · refine .inr (.inl ?_)
      rw [← star]
      exact List.mem_map_of_mem hp
    · exact .inr (.inr (corner hp))

end Spike.Linear
