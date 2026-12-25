import RowBox

/-! The leverage `h(x) = x·Bx` over a box of query rows is largest at a corner, because `h` is a
sum of squares of linear functions of `x`. Checking the corners therefore decides the box. -/

open Lean.Grind Std
namespace Spike.Linear

variable {n p : Nat} {R : Type}

/-- `x` with coordinate `i` replaced by `t`. -/
def put (x : Vec p R) (i : Fin p) (t : R) : Vec p R := fun j => if j = i then t else x j

/-- `l ≤ x ≤ u` in every coordinate. -/
def Between [LE R] (l u x : Vec p R) : Prop := ∀ i, l i ≤ x i ∧ x i ≤ u i

/-- Every coordinate of `x` is one of its two endpoints. -/
def IsCorner (l u x : Vec p R) : Prop := ∀ i, x i = l i ∨ x i = u i

theorem put_self (x : Vec p R) (i : Fin p) : put x i (x i) = x := by
  funext j
  unfold put
  split
  · next h => rw [h]
  · rfl

theorem Between.put [LE R] {l u x : Vec p R} (h : Between l u x) (i : Fin p) {t : R}
    (ht : l i ≤ t ∧ t ≤ u i) : Between l u (put x i t) := by
  intro j
  unfold Linear.put
  split
  · next e => exact e ▸ ht
  · exact h j

variable [CommRing R]

private theorem put_step (x : Vec p R) (i : Fin p) (t : R) :
    diff (put x i t) x = fun j => unit i j * (t - x i) := by
  funext j
  by_cases h : j = i
  · subst h; simp only [diff, put, unit, ite_true]; grind
  · simp only [diff, put, unit, h, Ne.symm h, ite_false]; grind

private theorem inner (B : Mat p p R) (i : Fin p) (s : R) :
    mv B (fun j => unit i j * s) i = leverage B (unit i) * s := by
  rw [leverage, dot_unit]
  exact dot_scale _ _ _

/-- Replacing one coordinate changes the leverage by a quadratic in the step `t − xᵢ`. -/
theorem leverage_put {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) (x : Vec p R)
    (i : Fin p) (t : R) : leverage B (put x i t) = leverage B x + 2 * ((t - x i) * mv B x i) +
      (t - x i) * (t - x i) * leverage B (unit i) := by
  have along (z : Vec p R) : dot (fun j => unit i j * (t - x i)) z = (t - x i) * z i := by
    rw [dot_comm, dot_scale, dot_comm, dot_unit]
    exact CommSemiring.mul_comm _ _
  have sym : dot x (mv B (put x i t)) = dot (put x i t) (mv B x) := by
    change covariance B _ _ = covariance B _ _
    rw [covariance_identity inv, covariance_identity inv, dot_comm]
  have whole : dot (diff (put x i t) x) (mv B (diff (put x i t) x)) =
      leverage B (put x i t) - 2 * dot (put x i t) (mv B x) + leverage B x := by
    rw [mv_diff, dot_comm, dot_diff, dot_comm (mv B _), dot_comm (mv B _), dot_diff, dot_diff, sym]
    unfold leverage
    grind
  have first : dot (diff (put x i t) x) (mv B x) = dot (put x i t) (mv B x) - leverage B x :=
    dot_diff _ _ _
  rw [put_step, along] at first
  rw [put_step, along, inner] at whole
  grind

/-- The slope in coordinate `i` after replacing that coordinate. -/
theorem slope_put (B : Mat p p R) (x : Vec p R) (i : Fin p) (t : R) :
    mv B (put x i t) i = mv B x i + (t - x i) * leverage B (unit i) := by
  have := congrFun (mv_diff B (put x i t) x) i
  rw [put_step] at this
  rw [inner] at this
  simp only [diff] at this
  grind

variable [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

/-- Moving one coordinate to one of its two endpoints never lowers the leverage. No division is
needed, so this holds in every ordered commutative ring. -/
theorem leverage_put_max {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) (x : Vec p R)
    (i : Fin p) {l u : R} (hl : l ≤ x i) (hu : x i ≤ u) :
    leverage B x ≤ leverage B (put x i l) ∨ leverage B x ≤ leverage B (put x i u) := by
  have curve : 0 ≤ leverage B (unit i) := by
    rw [leverage_identity inv]
    exact (squares _).1
  have square (s : R) : 0 ≤ s * s * leverage B (unit i) :=
    OrderedRing.mul_nonneg (square_nonneg s) curve
  rcases IsLinearOrder.le_total 0 (mv B x i) with h | h
  · right
    have := OrderedRing.mul_nonneg (show 0 ≤ u - x i by grind) h
    have := square (u - x i)
    rw [leverage_put inv x i u]
    grind
  · left
    have := OrderedRing.mul_nonneg_of_nonpos_of_nonpos (show l - x i ≤ 0 by grind) h
    have := square (l - x i)
    rw [leverage_put inv x i l]
    grind

/-- **Corner maximum.** Every row in a box has at most the leverage of some corner. -/
theorem corner_maximum {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) {l u x : Vec p R}
    (hx : Between l u x) : ∃ v, IsCorner l u v ∧ Between l u v ∧ leverage B x ≤ leverage B v := by
  have sweep (k : Nat) : ∃ v, (∀ i : Fin p, i.val < k → v i = l i ∨ v i = u i) ∧ Between l u v ∧
      leverage B x ≤ leverage B v := by
    induction k with
    | zero => exact ⟨x, fun _ h => absurd h (Nat.not_lt_zero _), hx, le_refl _⟩
    | succ k ih =>
      obtain ⟨v, ends, box, le⟩ := ih
      by_cases hk : k < p
      · let i : Fin p := ⟨k, hk⟩
        have width := le_trans (box i).1 (box i).2
        have moved (t : R) (ht : t = l i ∨ t = u i) (j : Fin p) (hj : j.val < k + 1) :
            put v i t j = l j ∨ put v i t j = u j := by
          unfold put
          split
          · next e => exact e ▸ ht
          · next ne => exact ends j (by
              have : j.val ≠ k := fun e => ne (Fin.ext e)
              omega)
        rcases leverage_put_max inv v i (box i).1 (box i).2 with h | h
        · exact ⟨_, moved _ (.inl rfl), box.put i ⟨le_refl _, width⟩, le_trans le h⟩
        · exact ⟨_, moved _ (.inr rfl), box.put i ⟨width, le_refl _⟩, le_trans le h⟩
      · exact ⟨v, fun i _ => ends i (by omega), box, le⟩
  obtain ⟨v, ends, box, le⟩ := sweep p
  exact ⟨v, fun i => ends i i.isLt, box, le⟩

/-- **Threshold.** A nonempty box stays within any limit exactly when its corners do. -/
theorem corners_within_iff {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B)
    {l u : Vec p R} (order : ∀ i, l i ≤ u i) (T : R) :
    (∀ x, Between l u x → leverage B x ≤ T) ↔ ∀ v, IsCorner l u v → leverage B v ≤ T := by
  refine ⟨fun h v hv => h v fun i => ?_, fun h x hx => ?_⟩
  · rcases hv i with e | e <;> rw [e]
    · exact ⟨le_refl _, order i⟩
    · exact ⟨order i, le_refl _⟩
  · obtain ⟨v, hv, _, le⟩ := corner_maximum inv hx
    exact le_trans le (h v hv)

/-- **Branching.** Fixing one coordinate at each of its endpoints loses nothing. -/
theorem branch_iff {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) {l u : Vec p R}
    (i : Fin p) (order : l i ≤ u i) (T : R) :
    (∀ x, Between l u x → leverage B x ≤ T) ↔
      (∀ x, Between l (put u i (l i)) x → leverage B x ≤ T) ∧
      (∀ x, Between (put l i (u i)) u x → leverage B x ≤ T) := by
  constructor
  · refine fun h => ⟨fun x hx => h x fun j => ?_, fun x hx => h x fun j => ?_⟩ <;>
      have := hx j <;> unfold put at this <;> split at this
    · next e => subst e; exact ⟨this.1, le_trans this.2 order⟩
    · exact this
    · next e => subst e; exact ⟨le_trans order this.1, this.2⟩
    · exact this
  · intro ⟨low, high⟩ x hx
    rcases leverage_put_max inv x i (hx i).1 (hx i).2 with h | h
    · refine le_trans h (low _ fun j => ?_)
      unfold put
      split
      · next e => subst e; exact ⟨le_refl _, le_refl _⟩
      · exact hx j
    · refine le_trans h (high _ fun j => ?_)
      unfold put
      split
      · next e => subst e; exact ⟨le_refl _, le_refl _⟩
      · exact hx j

/-- **Fixed sign.** When the slopes at the two ends of coordinate `i` have a nonnegative sum, the
upper end is the better one. -/
theorem upper_end {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) (x : Vec p R)
    (i : Fin p) {l u : R} (hl : l ≤ x i) (hu : x i ≤ u)
    (sign : 0 ≤ mv B (put x i l) i + mv B (put x i u) i) :
    leverage B x ≤ leverage B (put x i u) := by
  have low := leverage_put inv x i l
  have high := leverage_put inv x i u
  rw [slope_put, slope_put] at sign
  have := OrderedRing.mul_nonneg (show 0 ≤ u - l by grind) sign
  rcases leverage_put_max inv x i hl hu with h | h
  · grind
  · exact h

/-- **Fixed sign.** The same for the lower end and a sum that is at most zero. -/
theorem lower_end {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) (x : Vec p R)
    (i : Fin p) {l u : R} (hl : l ≤ x i) (hu : x i ≤ u)
    (sign : mv B (put x i l) i + mv B (put x i u) i ≤ 0) :
    leverage B x ≤ leverage B (put x i l) := by
  have low := leverage_put inv x i l
  have high := leverage_put inv x i u
  rw [slope_put, slope_put] at sign
  have := OrderedRing.mul_nonneg_of_nonpos_of_nonpos (show l - u ≤ 0 by grind) sign
  rcases leverage_put_max inv x i hl hu with h | h
  · exact h
  · grind

section Settle
variable [DecidableLE R]

private theorem dot_near {d r w : Vec n R} (hd : ∀ i, -r i ≤ d i ∧ d i ≤ r i) :
    -dot r (fun i => abs (w i)) ≤ dot w d ∧ dot w d ≤ dot r (fun i => abs (w i)) := by
  induction n with
  | zero => simp only [dot, total]; grind
  | succ n ih =>
    have := ih (w := fun i => w i.succ) fun i => hd i.succ
    have hd := hd 0
    have hw := abs_bounds (w 0)
    have := OrderedRing.mul_nonneg (show 0 ≤ r 0 - d 0 by grind) (show 0 ≤ abs (w 0) + w 0 by grind)
    have := OrderedRing.mul_nonneg (show 0 ≤ r 0 + d 0 by grind) (show 0 ≤ abs (w 0) - w 0 by grind)
    have := OrderedRing.mul_nonneg (show 0 ≤ r 0 - d 0 by grind) (show 0 ≤ abs (w 0) - w 0 by grind)
    have := OrderedRing.mul_nonneg (show 0 ≤ r 0 + d 0 by grind) (show 0 ≤ abs (w 0) + w 0 by grind)
    simp only [dot, total] at *
    grind

private theorem middle (B : Mat p p R) {c r x : Vec p R} (i : Fin p)
    (hx : Between (fun j => c j - r j) (fun j => c j + r j) x) :
    let reach := dot (put r i 0) fun j => abs (B i j)
    let ends := mv B (put x i (c i - r i)) i + mv B (put x i (c i + r i)) i
    2 * (mv B c i - reach) ≤ ends ∧ ends ≤ 2 * (mv B c i + reach) := by
  have near (j : Fin p) : -put r i 0 j ≤ diff (put x i (c i)) c j ∧
      diff (put x i (c i)) c j ≤ put r i 0 j := by
    have := hx j
    unfold put diff
    split
    · next e => subst e; grind
    · grind
  have bound := dot_near (w := B i) near
  have split := congrFun (mv_diff B (put x i (c i)) c) i
  change dot (B i) _ = mv B _ i - mv B c i at split
  rw [split] at bound
  rw [slope_put] at bound
  simp only [slope_put]
  grind

/-- **Settling, upper end.** In the box `|x − c| ≤ r`, a slope `(Bc)ᵢ` of at least
`∑ rⱼ|Bᵢⱼ|` over `j ≠ i` makes the upper end of coordinate `i` best, whatever the others are. -/
theorem settle_upper {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) {c r x : Vec p R}
    (i : Fin p) (hx : Between (fun j => c j - r j) (fun j => c j + r j) x)
    (gap : dot (put r i 0) (fun j => abs (B i j)) ≤ mv B c i) :
    leverage B x ≤ leverage B (put x i (c i + r i)) := by
  have := (middle B i hx).1
  exact upper_end inv x i (hx i).1 (hx i).2 (by grind)

/-- **Settling, lower end.** -/
theorem settle_lower {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) {c r x : Vec p R}
    (i : Fin p) (hx : Between (fun j => c j - r j) (fun j => c j + r j) x)
    (gap : dot (put r i 0) (fun j => abs (B i j)) ≤ -mv B c i) :
    leverage B x ≤ leverage B (put x i (c i - r i)) := by
  have := (middle B i hx).2
  exact lower_end inv x i (hx i).1 (hx i).2 (by grind)

end Settle

/-! The computed decision. Corners are numbered by the bits of a `p`-bit word. -/

/-- The corner that takes `u i` where bit `i` is set and `l i` elsewhere. -/
def corner {S : Type} (l u : Vec p S) (b : BitVec p) : Vec p S := fun i => if b[i] then u i else l i

/-- Whether every corner has at most `1 + s` times the leverage of some training row. -/
def cornersWithin (X : Mat n p Rat) (D : Inverse p) (l u : Vec p Rat) (s : Rat) : Bool :=
  gramCheck X D && decide (0 ≤ s) && decide (∀ i, l i ≤ u i) &&
    decide (∀ b : BitVec p, ∃ i, leverage D.matrix (corner l u b) ≤ (1 + s) * leverage D.matrix (X i))

theorem cornersWithin_iff (X : Mat n p Rat) (D : Inverse p) (l u : Vec p Rat) (s : Rat) :
    cornersWithin X D l u s ↔ gramCheck X D ∧ 0 ≤ s ∧ (∀ i, l i ≤ u i) ∧
      ∀ b : BitVec p, ∃ i, leverage D.matrix (corner l u b) ≤ (1 + s) * leverage D.matrix (X i) := by
  simp [cornersWithin, and_assoc]

private theorem bits (f : Fin p → Bool) : ∃ b : BitVec p, ∀ i : Fin p, b[i] = f i := by
  refine ⟨(BitVec.ofBoolListLE (List.ofFn f)).cast (List.length_ofFn), fun i => ?_⟩
  have := i.isLt
  simp [← BitVec.getLsbD_eq_getElem]

omit [CommRing R] [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R] in
theorem isCorner_iff (l u v : Vec p R) : IsCorner l u v ↔ ∃ b, v = corner l u b := by
  classical
  constructor
  · intro h
    obtain ⟨b, hb⟩ := bits fun i => decide (v i = u i)
    refine ⟨b, funext fun i => ?_⟩
    by_cases e : v i = u i
    · simp [corner, hb, e]
    · simp [corner, hb, (h i).resolve_right e]
  · rintro ⟨b, rfl⟩ i
    unfold corner
    split
    · exact .inr rfl
    · exact .inl rfl

omit [CommRing R] [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R] in
theorem cast_corner (f : Rat → R) (l u : Vec p Rat) (b : BitVec p) :
    corner (liftV f l) (liftV f u) b = liftV f (corner l u b) := by
  funext i
  simp only [corner, liftV]
  split <;> rfl

variable [DecidableLE R]

omit [CommRing R] [LT R] [LawfulOrderLT R] [OrderedRing R] in
private theorem largest_attained [CommRing R] {f : Vec n R} (rows : 0 < n) (h : ∀ i, 0 ≤ f i) :
    ∃ i, largest f = f i := by
  induction n with
  | zero => omega
  | succ n ih =>
    simp only [largest]
    split
    · next le =>
      by_cases hn : 0 < n
      · obtain ⟨i, hi⟩ := ih hn fun i => h i.succ
        exact ⟨i.succ, hi⟩
      · have : n = 0 := by omega
        subst this
        exact ⟨0, le_antisymm (h 0) le⟩
    · exact ⟨0, rfl⟩

/-- **Exact box decision.** For a certified design with at least one row, the corner check passes
exactly when every row in the box, in any ordered extension of the rationals, has at most `1 + s`
times the largest training leverage. -/
theorem cornersWithin_exact (e : Embedding R) (X : Mat n p Rat) (D : Inverse p) (l u : Vec p Rat)
    (s : Rat) (ok : gramCheck X D) (hs : 0 ≤ s) (order : ∀ i, l i ≤ u i) (rows : 0 < n)
    {B : Mat p p R} (inv : RightInverse (liftM e.cast X) B) :
    cornersWithin X D l u s ↔ ∀ x, Between (liftV e.cast l) (liftV e.cast u) x →
      leverage B x ≤ (1 + e.cast s) * maxLeverage e X B := by
  have cert := leverage_unique inv (gram_sound e X D ok)
  have at_corner (b : BitVec p) : leverage B (corner (liftV e.cast l) (liftV e.cast u) b) =
      e.cast (leverage D.matrix (corner l u b)) := by
    rw [cert, cast_leverage, cast_corner]
  have limit (i : Fin n) : e.cast ((1 + s) * leverage D.matrix (X i)) =
      (1 + e.cast s) * leverage B (liftM e.cast X i) := by
    rw [e.mul, e.add, e.one, cast_leverage, cert]
    rfl
  have slack := e.le hs
  rw [e.zero] at slack
  obtain ⟨top, htop⟩ := largest_attained rows fun i =>
    show 0 ≤ leverage B (liftM e.cast X i) by rw [leverage_identity inv]; exact (squares _).1
  refine Iff.trans ?_ (corners_within_iff inv (l := liftV e.cast l) (u := liftV e.cast u)
    (fun i => e.le (order i)) _).symm
  rw [cornersWithin_iff]
  constructor
  · rintro ⟨_, _, _, all⟩ v hv
    obtain ⟨b, rfl⟩ := (isCorner_iff _ _ _).mp hv
    obtain ⟨i, le⟩ := all b
    have le := e.le le
    rw [limit] at le
    rw [at_corner]
    refine le_trans le ?_
    have : leverage B (liftM e.cast X i) ≤ maxLeverage e X B :=
      (largest_le_iff (fun i => leverage B (liftM e.cast X i)) (largest_nonneg _)).mp (le_refl _) i
    have := OrderedRing.mul_nonneg (show 0 ≤ 1 + e.cast s by grind)
      (show 0 ≤ maxLeverage e X B - leverage B (liftM e.cast X i) by grind)
    grind
  · refine fun all => ⟨ok, hs, order, fun b => ⟨top, Classical.byContradiction fun no => ?_⟩⟩
    have less := e.lt (not_le.mp no)
    have le := all _ ((isCorner_iff _ _ _).mpr ⟨b, rfl⟩)
    rw [at_corner, maxLeverage, htop] at le
    rw [limit] at less
    exact not_le.mpr less le

/-- When the check fails, a rational corner of the box exceeds the limit. -/
theorem cornersWithin_beyond (e : Embedding R) (X : Mat n p Rat) (D : Inverse p)
    (l u : Vec p Rat) (s : Rat) (ok : gramCheck X D) (hs : 0 ≤ s) (order : ∀ i, l i ≤ u i)
    (rows : 0 < n) {B : Mat p p R} (inv : RightInverse (liftM e.cast X) B)
    (no : cornersWithin X D l u s = false) :
    ∃ b, (1 + e.cast s) * maxLeverage e X B < leverage B (liftV e.cast (corner l u b)) := by
  refine Classical.byContradiction fun none => ?_
  have pass := (cornersWithin_exact e X D l u s ok hs order rows inv).mpr
    ((corners_within_iff inv (fun i => e.le (order i)) _).mpr fun v hv => by
      obtain ⟨b, rfl⟩ := (isCorner_iff _ _ _).mp hv
      exact not_lt.mp fun h => none ⟨b, cast_corner e.cast l u b ▸ h⟩)
  rw [no] at pass
  exact absurd pass (by decide)

end Spike.Linear
