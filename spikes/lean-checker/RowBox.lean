import StableSupport
import Fit

/-! A support test for a whole box of query rows. The leverage `h(x) = x·Hx` of every row with
`|x − c| ≤ r` is at most `h(c) + 2∑ rᵢ|(Hc)ᵢ| + ∑ rᵢrⱼ|Hᵢⱼ|`. -/

open Lean.Grind Std
namespace Spike.Linear

variable {n p : Nat}

/-- `h(c) + 2∑ rᵢ|(Hc)ᵢ| + ∑ rᵢrⱼ|Hᵢⱼ|` -/
def rowBoxBound (H : Mat p p Rat) (c r : Vec p Rat) : Rat :=
  leverage H c + 2 * dot r (fun i => abs (mv H c i)) + dot r (mv (fun i j => abs (H i j)) r)

/-- Whether the certified bound for the box `|x − c| ≤ r` is at most `1 + s` times the leverage of
some training row. `false` leaves the box undecided unless its width is zero. -/
def rowBoxWithin (X : Mat n p Rat) (D : Inverse p) (c r : Vec p Rat) (s : Rat) : Bool :=
  let bound := rowBoxBound D.matrix c r
  gramCheck X D && decide (0 ≤ s) && decide (∀ i, 0 ≤ r i) &&
    decide (∃ i, bound ≤ (1 + s) * leverage D.matrix (X i))

theorem rowBoxWithin_iff (X : Mat n p Rat) (D : Inverse p) (c r : Vec p Rat) (s : Rat) :
    rowBoxWithin X D c r s ↔ gramCheck X D ∧ 0 ≤ s ∧ (∀ i, 0 ≤ r i) ∧
      ∃ i, rowBoxBound D.matrix c r ≤ (1 + s) * leverage D.matrix (X i) := by
  simp [rowBoxWithin, and_assoc]

/-- A box of zero width has the leverage of its center as its bound. -/
theorem rowBoxBound_zero (H : Mat p p Rat) (c : Vec p Rat) :
    rowBoxBound H c (fun _ => 0) = leverage H c := by
  rw [rowBoxBound, dot_zero, dot_zero]
  grind

variable {R : Type} [CommRing R]

/-- Any two inverses of a Gram matrix give the same leverage. -/
theorem leverage_unique {X : Mat n p R} {A B : Mat p p R} (ha : RightInverse X A)
    (hb : RightInverse X B) (q : Vec p R) : leverage A q = leverage B q :=
  congrArg (dot q) (unique_solution ha (by rw [ha, hb]))

private theorem expand {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) (c x : Vec p R) :
    leverage B x = leverage B c + 2 * dot (diff x c) (mv B c) + dot (diff x c) (mv B (diff x c)) := by
  have sym : dot c (mv B x) = dot x (mv B c) := by
    change covariance B c x = covariance B x c
    rw [covariance_identity inv, covariance_identity inv, dot_comm]
  rw [mv_diff, dot_diff, dot_diff, dot_comm x (diff _ _), dot_comm c (diff _ _), dot_diff, dot_diff,
    dot_comm _ x, dot_comm _ x, dot_comm _ c, dot_comm _ c, sym]
  unfold leverage
  grind

variable [LE R] [LT R]

/-- `|x − c| ≤ r` in every coordinate. The coordinates of `x` can be irrational. -/
def InRowBox [DecidableLE R] (e : Embedding R) (c r : Vec p Rat) (x : Vec p R) : Prop :=
  ∀ i, abs (x i - e.cast (c i)) ≤ e.cast (r i)

variable [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

private theorem dot_bounds {d r w a : Vec n R} (hd : ∀ i, -r i ≤ d i ∧ d i ≤ r i)
    (hw : ∀ i, -a i ≤ w i ∧ w i ≤ a i) : -dot r a ≤ dot d w ∧ dot d w ≤ dot r a := by
  induction n with
  | zero => simp only [dot, total]; grind
  | succ n ih =>
    have := ih (fun i => hd i.succ) fun i => hw i.succ
    have hd := hd 0
    have hw := hw 0
    have := OrderedRing.mul_nonneg (show 0 ≤ r 0 - d 0 by grind) (show 0 ≤ a 0 + w 0 by grind)
    have := OrderedRing.mul_nonneg (show 0 ≤ r 0 + d 0 by grind) (show 0 ≤ a 0 - w 0 by grind)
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

/-- **Leverage over a box.** The computed bound covers the exact leverage of every row in the box,
for any inverse `B` of the exact Gram matrix. -/
theorem rowBoxBound_sound (e : Embedding R) (X : Mat n p Rat) (D : Inverse p) (c r : Vec p Rat)
    (ok : gramCheck X D) {B : Mat p p R} (inv : RightInverse (liftM e.cast X) B) {x : Vec p R}
    (hx : InRowBox e c r x) : leverage B x ≤ e.cast (rowBoxBound D.matrix c r) := by
  have cert := gram_sound e X D ok
  have near (i : Fin p) : -liftV e.cast r i ≤ diff x (liftV e.cast c) i ∧
      diff x (liftV e.cast c) i ≤ liftV e.cast r i := by
    have := abs_bounds (x i - e.cast (c i))
    have := hx i
    simp only [diff, liftV]
    grind
  have linear := (dot_bounds near fun i => cast_abs e (mv D.matrix c i)).2
  have square := (dot_bounds near fun i => dot_bounds (fun j => cast_abs e (D.matrix i j)) near).2
  change dot _ (liftV e.cast (mv D.matrix c)) ≤ _ at linear
  change dot _ (mv (liftM e.cast D.matrix) _) ≤
    dot _ (mv (liftM e.cast fun i j => abs (D.matrix i j)) _) at square
  rw [cast_mv] at linear
  rw [leverage_unique inv cert, expand cert (liftV e.cast c), rowBoxBound,
    show ∀ a b d : Rat, a + 2*b + d = a + (b + b) + d by grind, e.add, e.add, e.add,
    cast_leverage, cast_dot, cast_dot, cast_mv]
  change dot _ _ ≤ dot _ (liftV e.cast fun i => abs (mv D.matrix c i)) at linear
  grind

/-- One training row covers the whole box. -/
theorem rowBoxWithin_row (e : Embedding R) (X : Mat n p Rat) (D : Inverse p) (c r : Vec p Rat)
    (s : Rat) (ok : rowBoxWithin X D c r s) : ∃ i, ∀ B : Mat p p R, RightInverse (liftM e.cast X) B →
      ∀ x, InRowBox e c r x → leverage B x ≤ (1 + e.cast s) * leverage B (liftM e.cast X i) := by
  obtain ⟨gram, _, _, i, le⟩ := (rowBoxWithin_iff X D c r s).mp ok
  refine ⟨i, fun B inv x hx => le_trans (rowBoxBound_sound e X D c r gram inv hx) ?_⟩
  have := e.le le
  rw [e.mul, e.add, e.one, cast_leverage, leverage_unique (gram_sound e X D gram) inv] at this
  exact this

/-- **Box decision.** `true` proves that `X` has full column rank and that every row in the box, in
any ordered extension of the rationals, has at most `1 + s` times the largest training leverage. -/
theorem rowBoxWithin_sound (e : Embedding R) (X : Mat n p Rat) (D : Inverse p) (c r : Vec p Rat)
    (s : Rat) (ok : rowBoxWithin X D c r s) :
    (∃ B : Mat p p R, RightInverse (liftM e.cast X) B) ∧
    ∀ B : Mat p p R, RightInverse (liftM e.cast X) B →
      ∀ x, InRowBox e c r x → leverage B x ≤ (1 + e.cast s) * maxLeverage e X B := by
  obtain ⟨gram, hs, _⟩ := (rowBoxWithin_iff X D c r s).mp ok
  obtain ⟨i, row⟩ := rowBoxWithin_row e X D c r s ok
  refine ⟨⟨_, gram_sound e X D gram⟩, fun B inv x hx => le_trans (row B inv x hx) ?_⟩
  have slack := e.le hs
  rw [e.zero] at slack
  have top : leverage B (liftM e.cast X i) ≤ maxLeverage e X B :=
    (largest_le_iff (fun i => leverage B (liftM e.cast X i)) (largest_nonneg _)).mp (le_refl _) i
  have := OrderedRing.mul_nonneg (show 0 ≤ 1 + e.cast s by grind)
    (show 0 ≤ maxLeverage e X B - leverage B (liftM e.cast X i) by grind)
  grind

omit [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R] in
private theorem largest_scaled {f : Vec n R} {m k : R} (pos : 0 < k) (h : ∀ i, m * f i < k) :
    m * largest f < k := by
  induction n with
  | zero => simp only [largest]; grind
  | succ n ih =>
    have := ih fun i => h i.succ
    have := h 0
    simp only [largest]
    split <;> assumption

/-- **Zero width.** For a single row the decision is exact: `false` puts the row beyond `1 + s`
times the largest training leverage. -/
theorem rowBoxWithin_zero (e : Embedding R) (X : Mat n p Rat) (D : Inverse p) (c : Vec p Rat)
    (s : Rat) (ok : gramCheck X D) (hs : 0 ≤ s) (rows : 0 < n) {B : Mat p p R}
    (inv : RightInverse (liftM e.cast X) B) :
    rowBoxWithin X D c (fun _ => 0) s ↔
      leverage B (liftV e.cast c) ≤ (1 + e.cast s) * maxLeverage e X B := by
  constructor
  · intro pass
    refine (rowBoxWithin_sound e X D c _ s pass).2 B inv _ fun i => le_of_eq ?_
    rw [liftV, show e.cast (c i) - e.cast (c i) = 0 by grind, e.zero, abs, ite_eq_left (le_refl _)]
  · intro le
    refine (rowBoxWithin_iff ..).mpr ⟨ok, hs, fun _ => Rat.le_refl, Classical.byContradiction fun none => ?_⟩
    rw [rowBoxBound_zero] at none
    have cert := gram_sound e X D ok
    have less (i : Fin n) : (1 + e.cast s) * leverage B (liftM e.cast X i) < leverage B (liftV e.cast c) := by
      have := e.lt (not_le.mp fun h => none ⟨i, h⟩)
      rw [e.mul, e.add, e.one, cast_leverage, cast_leverage, leverage_unique cert inv,
        leverage_unique cert inv] at this
      exact this
    have slack := e.le hs
    rw [e.zero] at slack
    have first : 0 ≤ leverage B (liftM e.cast X ⟨0, rows⟩) := by
      rw [leverage_identity inv]
      exact (squares _).1
    have := OrderedRing.mul_nonneg (show 0 ≤ 1 + e.cast s by grind) first
    have := largest_scaled (lt_of_le_of_lt this (less _)) less
    exact not_le.mpr this le

end Spike.Linear
