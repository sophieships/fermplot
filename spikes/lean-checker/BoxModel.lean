import Surface

open Std Lean.Grind
namespace Spike.Linear

structure Model where
  inv : Inverse 10
  b : Vec 10 Rat
  variance : Rat
  H : Rat

variable {n : Nat}

def checked (s : Study n) (m : Model) : Bool :=
  let X := design s.points
  let B := m.inv.matrix
  decide (10 < n ∧ gramCheck X m.inv ∧
    (∀ j, m.b j = beta X B s.y j) ∧
    0 ≤ m.variance ∧ m.variance * ((n-10 : Nat) : Rat) = rss X s.y m.b ∧
    (∃ i, m.H = leverage B (X i)) ∧ (∀ i, leverage B (X i) ≤ m.H))

def spans (s : Study n) : Bool :=
  let spansAxis := fun (d : Point Rat → Rat) (w : Interval) =>
    decide ((∃ i, d (s.points i) ≤ w.lo) ∧ (∃ i, w.hi ≤ d (s.points i)))
  spansAxis Point.a s.box.a && spansAxis Point.b s.box.b && spansAxis Point.c s.box.c

variable {R : Type} [CommRing R] [LE R] [LT R] (e : Embedding R)

def FitBox (s : Study n) (m : Model) : Prop :=
  let X := liftM e.cast (design s.points)
  let B := liftM e.cast m.inv.matrix
  let Y := liftV e.cast s.y
  let b := liftV e.cast m.b
  10 < n ∧ RightInverse X B ∧ b = beta X B Y ∧
    (∀ z, rss X Y b ≤ rss X Y z ∧ (rss X Y z = rss X Y b → z = b)) ∧
    0 ≤ e.cast m.variance ∧ e.cast m.variance * e.cast ((n-10 : Nat) : Rat) = rss X Y b ∧
    (∃ i, e.cast m.H = leverage B (X i)) ∧ (∀ i, leverage B (X i) ≤ e.cast m.H)

variable [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

theorem checked_sound (s : Study n) (m : Model) (ok : checked s m) : FitBox e s m := by
  simp only [checked, decide_eq_true_eq] at ok
  obtain ⟨hn,hg,hb,hv,hr,⟨i,hi⟩,hH⟩ := ok
  have inv := gram_sound e (design s.points) m.inv hg
  have b : liftV e.cast m.b = beta (liftM e.cast (design s.points))
      (liftM e.cast m.inv.matrix) (liftV e.cast s.y) := by
    rw [funext hb, beta, cast_mv, cast_mv]
    rfl
  refine ⟨hn, inv, b, ?_, ?_, ?_, ⟨i, ?_⟩, ?_⟩
  · rw [b]
    exact least_squares inv _
  · simpa only [e.zero] using e.le hv
  · rw [← e.mul, hr, rss, cast_dot, cast_diff, cast_mv]
    rfl
  · rw [hi, cast_leverage]
    rfl
  · intro j
    exact le_trans (le_of_eq (cast_leverage e _ _).symm) (e.le (hH j))

def InRanges (s : Study n) (x : Point R) : Prop :=
  let within := fun (f : Point Rat → Rat) (z : R) =>
    (∃ i, e.cast (f (s.points i)) ≤ z) ∧ (∃ i, z ≤ e.cast (f (s.points i)))
  within Point.a x.a ∧ within Point.b x.b ∧ within Point.c x.c

omit [OrderedRing R] [LawfulOrderLT R] in
theorem spans_sound (s : Study n) (ok : spans s) (x : Point R) (hx : Inside e.cast s.box x) :
    InRanges e s x := by
  simp only [spans, Bool.and_eq_true, decide_eq_true_eq] at ok
  obtain ⟨⟨⟨⟨i,a⟩,⟨j,b⟩⟩,⟨⟨k,c⟩,⟨l,d⟩⟩⟩,⟨⟨p,u⟩,⟨q,v⟩⟩⟩ := ok
  exact ⟨⟨⟨i,le_trans (e.le a) hx.1.1⟩,⟨j,le_trans hx.1.2 (e.le b)⟩⟩,
    ⟨⟨k,le_trans (e.le c) hx.2.1.1⟩,⟨l,le_trans hx.2.1.2 (e.le d)⟩⟩,
    ⟨⟨p,le_trans (e.le u) hx.2.2.1⟩,⟨q,le_trans hx.2.2.2 (e.le v)⟩⟩⟩

omit [OrderedRing R] in
theorem reflect_le (a b : Rat) : e.cast a ≤ e.cast b ↔ a ≤ b :=
  ⟨fun h => not_lt.mp fun k => (not_le.mpr (e.lt k)) h, e.le⟩

omit [OrderedRing R] in
theorem spans_needed (s : Study n)
    (hw : s.box.a.lo ≤ s.box.a.hi ∧ s.box.b.lo ≤ s.box.b.hi ∧ s.box.c.lo ≤ s.box.c.hi)
    (h : ∀ x, Inside e.cast s.box x → InRanges e s x) : spans s := by
  have bands := And.intro (e.le hw.1)
    (And.intro (e.le hw.2.1) (e.le hw.2.2))
  have a := h (s.box.map (fun w => e.cast w.lo)) (by simp only [Inside, Point.map]; grind)
  have b := h (s.box.map (fun w => e.cast w.hi)) (by simp only [Inside, Point.map]; grind)
  simp only [InRanges, Point.map, reflect_le] at a b
  simp only [spans, Bool.and_eq_true, decide_eq_true_eq]
  exact ⟨⟨⟨a.1.1,b.1.2⟩,⟨a.2.1.1,b.2.1.2⟩⟩,⟨a.2.2.1,b.2.2.2⟩⟩

end Spike.Linear
