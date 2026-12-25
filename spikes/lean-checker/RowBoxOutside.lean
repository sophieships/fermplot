import RowBox

/-! A test that a whole box of query rows lies beyond the support limit. The inverse Gram matrix
has `d·Hd ≥ 0`, so every row with `|x − c| ≤ r` has leverage at least `h(c) − 2∑ rᵢ|(Hc)ᵢ|`. -/

open Lean.Grind Std
namespace Spike.Linear

variable {n p : Nat}

/-- `h(c) − 2∑ rᵢ|(Hc)ᵢ|` -/
def rowBoxLower (H : Mat p p Rat) (c r : Vec p Rat) : Rat :=
  leverage H c - 2 * dot r (fun i => abs (mv H c i))

/-- Whether the certified lower bound for the box `|x − c| ≤ r` is positive and exceeds `1 + s`
times the leverage of every training row. `false` leaves the box undecided. -/
def rowBoxBeyond (X : Mat n p Rat) (D : Inverse p) (c r : Vec p Rat) (s : Rat) : Bool :=
  let bound := rowBoxLower D.matrix c r
  gramCheck X D && decide (0 ≤ s) && decide (∀ i, 0 ≤ r i) && decide (0 < bound) &&
    decide (∀ i, (1 + s) * leverage D.matrix (X i) < bound)

theorem rowBoxBeyond_iff (X : Mat n p Rat) (D : Inverse p) (c r : Vec p Rat) (s : Rat) :
    rowBoxBeyond X D c r s ↔ gramCheck X D ∧ 0 ≤ s ∧ (∀ i, 0 ≤ r i) ∧
      0 < rowBoxLower D.matrix c r ∧
      ∀ i, (1 + s) * leverage D.matrix (X i) < rowBoxLower D.matrix c r := by
  simp [rowBoxBeyond, and_assoc]

/-- A box of zero width has the leverage of its center as its lower bound. -/
theorem rowBoxLower_zero (H : Mat p p Rat) (c : Vec p Rat) :
    rowBoxLower H c (fun _ => 0) = leverage H c := by
  rw [rowBoxLower, dot_zero]
  grind

variable {R : Type} [CommRing R]

private theorem expand {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) (c x : Vec p R) :
    leverage B x = leverage B c + 2 * dot (diff x c) (mv B c) + leverage B (diff x c) := by
  have sym : dot c (mv B x) = dot x (mv B c) := by
    change covariance B c x = covariance B x c
    rw [covariance_identity inv, covariance_identity inv, dot_comm]
  unfold leverage
  rw [mv_diff, dot_diff, dot_diff, dot_comm x (diff _ _), dot_comm c (diff _ _), dot_diff, dot_diff,
    dot_comm _ x, dot_comm _ x, dot_comm _ c, dot_comm _ c, sym]
  grind

variable [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

private theorem dot_lower {d r w a : Vec n R} (hd : ∀ i, -r i ≤ d i ∧ d i ≤ r i)
    (hw : ∀ i, -a i ≤ w i ∧ w i ≤ a i) : -dot r a ≤ dot d w := by
  induction n with
  | zero => simp only [dot, total]; grind
  | succ n ih =>
    have := ih (fun i => hd i.succ) fun i => hw i.succ
    have hd := hd 0
    have hw := hw 0
    have := OrderedRing.mul_nonneg (show 0 ≤ r 0 - d 0 by grind) (show 0 ≤ a 0 - w 0 by grind)
    have := OrderedRing.mul_nonneg (show 0 ≤ r 0 + d 0 by grind) (show 0 ≤ a 0 + w 0 by grind)
    simp only [dot, total] at *
    grind

private theorem cast_abs (e : Embedding R) (a : Rat) :
    -e.cast (abs a) ≤ e.cast a ∧ e.cast a ≤ e.cast (abs a) := by
  have ⟨lo, hi⟩ := abs_bounds a
  have lo := e.le (show 0 - abs a ≤ a by grind)
  rw [e.sub, e.zero] at lo
  exact ⟨by grind, e.le hi⟩

variable [DecidableLE R]

omit [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R] in
private theorem largest_scaled {f : Vec n R} {m k : R} (pos : m * 0 < k) (h : ∀ i, m * f i < k) :
    m * largest f < k := by
  induction n with
  | zero => simpa only [largest] using pos
  | succ n ih =>
    have := ih fun i => h i.succ
    have := h 0
    simp only [largest]
    split <;> assumption

/-- **Leverage over a box, from below.** Every row in the box has at least the computed leverage,
for any inverse `B` of the exact Gram matrix. -/
theorem rowBoxLower_sound (e : Embedding R) (X : Mat n p Rat) (D : Inverse p) (c r : Vec p Rat)
    (ok : gramCheck X D) {B : Mat p p R} (inv : RightInverse (liftM e.cast X) B) {x : Vec p R}
    (hx : InRowBox e c r x) : e.cast (rowBoxLower D.matrix c r) ≤ leverage B x := by
  have cert := gram_sound e X D ok
  have near (i : Fin p) : -liftV e.cast r i ≤ diff x (liftV e.cast c) i ∧
      diff x (liftV e.cast c) i ≤ liftV e.cast r i := by
    have := abs_bounds (x i - e.cast (c i))
    have := hx i
    simp only [diff, liftV]
    grind
  have linear := dot_lower near fun i => cast_abs e (mv D.matrix c i)
  change _ ≤ dot _ (liftV e.cast (mv D.matrix c)) at linear
  rw [cast_mv] at linear
  change -dot _ (liftV e.cast fun i => abs (mv D.matrix c i)) ≤ _ at linear
  have square : 0 ≤ leverage (liftM e.cast D.matrix) (diff x (liftV e.cast c)) := by
    rw [leverage_identity cert]
    exact (squares _).1
  rw [leverage_unique inv cert, expand cert (liftV e.cast c), rowBoxLower,
    show ∀ a b : Rat, a - 2*b = a - (b + b) by grind, e.sub, e.add, cast_leverage, cast_dot]
  grind

/-- **Box refusal.** `true` proves that `X` has full column rank and that every row in the box, in
any ordered extension of the rationals, exceeds `1 + s` times the largest training leverage. -/
theorem rowBoxBeyond_sound (e : Embedding R) (X : Mat n p Rat) (D : Inverse p) (c r : Vec p Rat)
    (s : Rat) (ok : rowBoxBeyond X D c r s) :
    (∃ B : Mat p p R, RightInverse (liftM e.cast X) B) ∧
    ∀ B : Mat p p R, RightInverse (liftM e.cast X) B →
      ∀ x, InRowBox e c r x → (1 + e.cast s) * maxLeverage e X B < leverage B x := by
  obtain ⟨gram, _, _, pos, rows⟩ := (rowBoxBeyond_iff X D c r s).mp ok
  have cert := gram_sound e X D gram
  refine ⟨⟨_, cert⟩, fun B inv x hx =>
    lt_of_lt_of_le (largest_scaled ?_ fun i => ?_) (rowBoxLower_sound e X D c r gram inv hx)⟩
  · have := e.lt pos
    rw [e.zero] at this
    grind
  · have := e.lt (rows i)
    rw [e.mul, e.add, e.one, cast_leverage, leverage_unique cert inv] at this
    exact this

/-- No box is both within the limit and beyond it. -/
theorem rowBoxBeyond_not_within (X : Mat n p Rat) (D : Inverse p) (c r : Vec p Rat) (s : Rat)
    (ok : rowBoxBeyond X D c r s) : rowBoxWithin X D c r s = false := by
  obtain ⟨_, _, hr, _, rows⟩ := (rowBoxBeyond_iff X D c r s).mp ok
  refine Bool.eq_false_iff.mpr fun pass => ?_
  obtain ⟨gram, _, _, i, le⟩ := (rowBoxWithin_iff X D c r s).mp pass
  have mem : InRowBox rationals c r c := fun j => by
    have := hr j
    change abs (c j - c j) ≤ r j
    rw [show c j - c j = 0 by grind, abs, ite_eq_left (le_refl _)]
    exact this
  have inv := gram_sound rationals X D gram
  have lo := rowBoxLower_sound rationals X D c r gram inv mem
  have hi := rowBoxBound_sound rationals X D c r gram inv mem
  exact not_lt.mpr (le_trans (le_trans lo hi) le) (rows i)

/-- **Zero width.** For a single row the two tests are complementary. -/
theorem rowBoxBeyond_zero (X : Mat n p Rat) (D : Inverse p) (c : Vec p Rat) (s : Rat)
    (ok : gramCheck X D) (hs : 0 ≤ s) (rows : 0 < n) :
    rowBoxBeyond X D c (fun _ => 0) s = !rowBoxWithin X D c (fun _ => 0) s := by
  cases h : rowBoxWithin X D c (fun _ => 0) s with
  | true =>
    refine Bool.eq_false_iff.mpr fun out => ?_
    rw [rowBoxBeyond_not_within X D c _ s out] at h
    contradiction
  | false =>
    have less (i : Fin n) : (1 + s) * leverage D.matrix (X i) < leverage D.matrix c :=
      not_le.mp fun le => Bool.eq_false_iff.mp h ((rowBoxWithin_iff ..).mpr
        ⟨ok, hs, fun _ => Rat.le_refl, i, by rwa [rowBoxBound_zero]⟩)
    have first : 0 ≤ leverage D.matrix (X ⟨0, rows⟩) := by
      have inv : RightInverse X D.matrix := gram_sound rationals X D ok
      rw [leverage_identity inv]
      exact (squares _).1
    have := OrderedRing.mul_nonneg (show 0 ≤ 1 + s by grind) first
    refine (rowBoxBeyond_iff ..).mpr ⟨ok, hs, fun _ => Rat.le_refl, ?_⟩
    rw [rowBoxLower_zero]
    exact ⟨lt_of_le_of_lt this (less _), less⟩

end Spike.Linear
