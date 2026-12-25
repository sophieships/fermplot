import Linear

open Lean.Grind Std
namespace Spike.Affine
open Linear OrderedRing Field.IsOrdered

/-- One end of a range. `shut` says that the end belongs to the range. -/
structure End (R : Type) where
  val : R
  shut : Bool
  deriving DecidableEq

structure Range (R : Type) where
  lo : End R
  hi : End R
  deriving DecidableEq

/-- A weight on one source. Terms with the same source read the same coordinate. -/
structure Term (n : Nat) (R : Type) where
  source : Fin n
  weight : R

variable {n m : Nat} {R : Type}

section Order
variable [LE R] [LT R]

def Below (e : End R) (x : R) : Prop := if e.shut then e.val ≤ x else e.val < x
def Above (e : End R) (x : R) : Prop := if e.shut then x ≤ e.val else x < e.val
def Range.Has (r : Range R) (x : R) : Prop := Below r.lo x ∧ Above r.hi x
def Box (b : Vec n (Range R)) (x : Vec n R) : Prop := ∀ i, (b i).Has (x i)

/-- The closed range of an `Interval`, in the ring that the points come from. -/
def closed (f : Rat → R) (i : Interval) : Range R := ⟨⟨f i.lo, true⟩, ⟨f i.hi, true⟩⟩

theorem closed_has (f : Rat → R) (i : Interval) (x : R) :
    (closed f i).Has x ↔ f i.lo ≤ x ∧ x ≤ f i.hi := by
  simp [closed, Range.Has, Below, Above]

instance [DecidableLE R] [DecidableLT R] (r : Range R) (x : R) : Decidable (r.Has x) := by
  unfold Range.Has Below Above
  infer_instance

private theorem below_le [IsLinearOrder R] [LawfulOrderLT R] {e : End R} {x : R}
    (h : Below e x) : e.val ≤ x := by
  unfold Below at h
  grind

private theorem has_weak [IsLinearOrder R] [LawfulOrderLT R] {r : Range R} {x : R} (h : r.Has x) :
    r.lo.val ≤ x ∧ x ≤ r.hi.val := by
  unfold Range.Has Below Above at h
  grind

end Order

section Ring
variable [CommRing R]

def eval : List (Term n R) → Vec n R → R
  | [], _ => 0
  | t :: ts, x => t.weight * x t.source + eval ts x

def collect : List (Term n R) → Vec n R
  | [], _ => 0
  | t :: ts, i => (if t.source = i then t.weight else 0) + collect ts i

private theorem total_add (u v : Vec n R) :
    total (fun i => u i + v i) = total u + total v := by
  induction n with
  | zero => simp [total, AddCommMonoid.zero_add]
  | succ n ih =>
    simp only [total]
    rw [ih (fun i => u i.succ) (fun i => v i.succ)]
    grind

private theorem dot_add (u v x : Vec n R) :
    dot (fun i => u i + v i) x = dot u x + dot v x := by
  unfold dot
  rw [← total_add]
  congr 1
  funext i
  exact Semiring.right_distrib _ _ _

private theorem total_neg (u : Vec n R) : total (fun i => -1 * u i) = -total u := by
  induction n with
  | zero => simp only [total]; grind
  | succ n ih =>
    simp only [total]
    rw [ih fun i => u i.succ]
    grind

private theorem dot_zero (x : Vec n R) : dot (fun _ => 0) x = 0 := by
  unfold dot
  induction n with
  | zero => rfl
  | succ n ih =>
    simp only [total]
    rw [ih fun i => x i.succ]
    grind

private theorem dot_single (s : Fin n) (w : R) (x : Vec n R) :
    dot (fun i => if s = i then w else 0) x = w * x s := by
  induction n with
  | zero => exact s.elim0
  | succ n ih =>
    cases s using Fin.cases with
    | zero =>
      have := dot_zero fun i : Fin n => x i.succ
      simp only [dot, total] at this ⊢
      simp only [(Fin.succ_ne_zero _).symm, ite_false, ite_true, this]
      grind
    | succ s =>
      have := ih s fun i => x i.succ
      simp only [dot, total] at this ⊢
      simp only [Fin.succ_ne_zero, Fin.succ_inj, ite_false, this]
      grind

/-- Repeated sources act through their summed weight only. -/
theorem eval_collect (ts : List (Term n R)) (x : Vec n R) : eval ts x = dot (collect ts) x := by
  induction ts with
  | nil => exact (dot_zero x).symm
  | cons t ts ih =>
    change _ = dot (fun i => (if t.source = i then t.weight else 0) + collect ts i) x
    rw [dot_add, dot_single, ← ih, eval]

private theorem dot_neg (w x : Vec n R) : dot (fun i => -w i) x = -dot w x := by
  unfold dot
  rw [← total_neg]
  congr 1
  funext i
  grind

/-- The point `a` with one source moved to `v`. -/
def swap (a : Vec n R) (i : Fin n) (v : R) : Vec n R := fun j => if i = j then v else a j

/-- The change when one source alone moves from its lower to its upper end. -/
def delta (ts : List (Term n R)) (b : Vec n (Range R)) (i : Fin n) : R :=
  let a := fun j => (b j).lo.val
  eval ts (swap a i (b i).hi.val) - eval ts a

theorem delta_eq (ts : List (Term n R)) (b : Vec n (Range R)) (i : Fin n) :
    delta ts b i = collect ts i * ((b i).hi.val - (b i).lo.val) := by
  have h : swap (fun j => (b j).lo.val) i (b i).hi.val = fun j =>
      (b j).lo.val + if i = j then (b i).hi.val - (b i).lo.val else 0 := by
    funext j
    unfold swap
    grind
  simp only [delta, eval_collect]
  rw [h, dot_comm, dot_add, dot_single, dot_comm]
  grind

private def path (a c : Vec n R) (s : R) : Vec n R := fun i => a i + s * (c i - a i)

private theorem dot_path (w a c : Vec n R) (s : R) :
    dot w (path a c s) = dot w a + s * (dot w c - dot w a) := by
  unfold dot path
  induction n with
  | zero => simp only [total]; grind
  | succ n ih =>
    simp only [total]
    rw [ih (fun i => w i.succ) (fun i => a i.succ) (fun i => c i.succ)]
    grind

def End.neg (e : End R) : End R := ⟨-e.val, e.shut⟩
def End.shift (k : R) (e : End R) : End R := ⟨k + e.val, e.shut⟩
def Range.neg (r : Range R) : Range R := ⟨r.hi.neg, r.lo.neg⟩

variable [LT R] [DecidableLT R]

/-- The least end of `w * x`. A zero weight gives a closed zero. -/
def low (w : R) (r : Range R) : End R :=
  if 0 < w then ⟨w * r.lo.val, r.lo.shut⟩
  else if w < 0 then ⟨w * r.hi.val, r.hi.shut⟩ else ⟨0, true⟩

def lows (w : Vec n R) (b : Vec n (Range R)) : End R :=
  ⟨total fun i => (low (w i) (b i)).val, decide (∀ i, (low (w i) (b i)).shut = true)⟩

def span (w : Vec n R) (b : Vec n (Range R)) : Range R :=
  ⟨lows w b, (lows (fun i => -w i) b).neg⟩

/-- The range of `k + eval ts x` over a box, from the weights collected by source. -/
def image (k : R) (ts : List (Term n R)) (b : Vec n (Range R)) : Range R :=
  let r := span (collect ts) b
  ⟨r.lo.shift k, r.hi.shift k⟩

end Ring

section Ordered
variable [CommRing R] [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

private theorem total_le {f g : Vec n R} (h : ∀ i, f i ≤ g i) : total f ≤ total g := by
  induction n with
  | zero => exact le_refl _
  | succ n ih =>
    have := ih fun i => h i.succ
    have := h 0
    simp only [total]
    grind

private theorem total_lt {f g : Vec n R} (h : ∀ i, f i ≤ g i) (j : Fin n) (hj : f j < g j) :
    total f < total g := by
  induction n with
  | zero => exact j.elim0
  | succ n ih =>
    simp only [total]
    cases j using Fin.cases with
    | zero =>
      have := total_le fun i => h i.succ
      grind
    | succ j =>
      have := ih (fun i => h i.succ) j hj
      have := h 0
      grind

private theorem above_neg (e : End R) (x : R) : Above e.neg x ↔ Below e (-x) := by
  unfold Above Below End.neg
  grind

private theorem neg_has (r : Range R) (x : R) : r.neg.Has x ↔ r.Has (-x) := by
  unfold Range.neg Range.Has Below Above End.neg
  grind

variable [DecidableLT R]

private theorem low_below (w : R) {r : Range R} {x : R} (h : r.Has x) :
    Below (low w r) (w * x) := by
  obtain ⟨hl, hu⟩ := h
  unfold Below Above at *
  unfold low
  split
  · rename_i hw
    have := fun h : r.lo.val < x => mul_lt_mul_of_pos_left h hw
    have := fun h : r.lo.val ≤ x => mul_le_mul_of_nonneg_left h (le_of_lt hw)
    grind
  split
  · rename_i hw
    have := fun h : x < r.hi.val => mul_lt_mul_of_neg_left h hw
    have := fun h : x ≤ r.hi.val => mul_le_mul_of_nonpos_left h (le_of_lt hw)
    grind
  · have : w = 0 := by grind
    subst this
    simp only [ite_true]
    grind

/-- No point of the box goes past the lower end, and none reaches an open one. -/
theorem lows_below (w : Vec n R) {b : Vec n (Range R)} {x : Vec n R} (h : Box b x) :
    Below (lows w b) (dot w x) := by
  have each i := low_below (w i) (h i)
  have weak i := below_le (each i)
  unfold Below lows
  simp only [decide_eq_true_eq]
  split
  · exact total_le weak
  · rename_i hs
    obtain ⟨j, hj⟩ := Classical.not_forall.mp hs
    refine total_lt weak j ?_
    have := each j
    simp only [Below, hj] at this
    simpa using this

/-- The lower corner; `p` fills the sources whose collected weight is zero. -/
def corner (w : Vec n R) (b : Vec n (Range R)) (p : Vec n R) : Vec n R := fun i =>
  if 0 < w i then (b i).lo.val else if w i < 0 then (b i).hi.val else p i

theorem dot_corner (w : Vec n R) (b : Vec n (Range R)) (p : Vec n R) :
    dot w (corner w b p) = (lows w b).val := by
  unfold dot lows
  congr 1
  funext i
  unfold corner low
  grind

theorem corner_box {w : Vec n R} {b : Vec n (Range R)} {p : Vec n R} (h : Box b p)
    (hs : (lows w b).shut = true) : Box b (corner w b p) := by
  intro i
  have hi := of_decide_eq_true hs i
  have hp := h i
  unfold low at hi
  unfold Range.Has Below Above at *
  unfold corner
  grind

/-- The sum reaches its lower end exactly when that end is shut. -/
theorem lows_attained (w : Vec n R) {b : Vec n (Range R)} {p : Vec n R} (h : Box b p) :
    (∃ x, Box b x ∧ dot w x = (lows w b).val) ↔ (lows w b).shut = true := by
  constructor
  · intro ⟨x, hx, hv⟩
    have := lows_below w hx
    unfold Below at this
    grind
  · exact fun hs => ⟨corner w b p, corner_box h hs, dot_corner w b p⟩

private theorem low_val (w : R) {r : Range R} (h : r.lo.val ≤ r.hi.val) :
    (low w r).val = w * r.lo.val +
      if w * (r.hi.val - r.lo.val) < 0 then w * (r.hi.val - r.lo.val) else 0 := by
  have := mul_nonneg (a := w) (b := r.hi.val - r.lo.val)
  have := mul_nonpos_of_nonpos_of_nonneg (a := w) (b := r.hi.val - r.lo.val)
  unfold low
  grind

/-- Moving one source at a time and adding the falls and the rises gives both exact ends. The
left-censored assays in `docs/contracts/reactor-balance.md` are bounded in this way. -/
theorem image_deltas (k : R) (ts : List (Term n R)) {b : Vec n (Range R)}
    (hb : ∀ i, (b i).lo.val ≤ (b i).hi.val) :
    let base := k + eval ts fun i => (b i).lo.val
    (image k ts b).lo.val =
        base + total (fun i => if delta ts b i < 0 then delta ts b i else 0) ∧
      (image k ts b).hi.val =
        base + total (fun i => if 0 < delta ts b i then delta ts b i else 0) := by
  have falls : (fun i => (low (collect ts i) (b i)).val) = fun i =>
      collect ts i * (b i).lo.val + if delta ts b i < 0 then delta ts b i else 0 :=
    funext fun i => by rw [low_val _ (hb i), delta_eq]
  have rises : (fun i => collect ts i * (b i).lo.val) = fun i =>
      -1 * (low (-collect ts i) (b i)).val +
        -1 * if 0 < delta ts b i then delta ts b i else 0 := by
    funext i
    rw [low_val _ (hb i), delta_eq]
    grind
  simp only [image, span, lows, End.shift, End.neg, eval_collect, dot]
  constructor
  · rw [falls, total_add]
    grind
  · rw [rises, total_add, total_neg, total_neg]
    grind

end Ordered

section Field
variable [Field R] [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

private theorem convex {r : Range R} {c p s : R} (hl : r.lo.val ≤ c) (hu : c ≤ r.hi.val)
    (hp : r.Has p) (h0 : 0 < s) (h1 : s ≤ 1) : r.Has (c + s * (p - c)) := by
  have ⟨pl, pu⟩ := has_weak hp
  have := mul_nonneg (le_of_lt h0) (b := p - r.lo.val) (by grind)
  have := mul_nonneg (le_of_lt h0) (b := r.hi.val - p) (by grind)
  have := mul_nonneg (a := 1 - s) (b := c - r.lo.val) (by grind) (by grind)
  have := mul_nonneg (a := 1 - s) (b := r.hi.val - c) (by grind) (by grind)
  have lt := fun h : r.lo.val < p => mul_pos h0 (b := p - r.lo.val) (by grind)
  have gt := fun h : p < r.hi.val => mul_pos h0 (b := r.hi.val - p) (by grind)
  unfold Range.Has Below Above at *
  grind

private theorem share {e d : R} (he : 0 < e) (hd : 0 ≤ d) :
    ∃ s, 0 < s ∧ s ≤ 1 ∧ s * (e + d) = e := by
  obtain ⟨i, hi, h1⟩ : ∃ i, 0 < i ∧ (e + d) * i = 1 :=
    ⟨_, inv_pos_iff.mpr (by grind), Field.mul_inv_cancel (by grind)⟩
  have := mul_nonneg hd (le_of_lt hi)
  exact ⟨e * i, mul_pos he hi, by grind, by grind⟩

variable [DecidableLT R]

/-- Values of the sum come as close to the lower end as asked, open or not. -/
theorem lows_approached (w : Vec n R) {b : Vec n (Range R)} {p : Vec n R} (h : Box b p) {t : R}
    (ht : (lows w b).val < t) : ∃ x, Box b x ∧ dot w x < t := by
  have hd := below_le (lows_below w h)
  obtain ⟨s, h0, h1, hs⟩ :=
    share (e := t - (lows w b).val) (d := dot w p - (lows w b).val) (by grind) (by grind)
  refine ⟨path (corner w b p) p s, fun i => ?_, ?_⟩
  · have hp := h i
    have := has_weak hp
    refine convex ?_ ?_ hp h0 h1 <;> unfold corner <;> grind
  · rw [dot_path, dot_corner]
    have := mul_pos h0 (b := t - (lows w b).val) (by grind)
    grind

private theorem reach (w : Vec n R) {b : Vec n (Range R)} {p : Vec n R} (h : Box b p) {y : R}
    (hy : Below (lows w b) y) : ∃ x, Box b x ∧ dot w x ≤ y := by
  by_cases ht : (lows w b).val < y
  · obtain ⟨x, hx, hv⟩ := lows_approached w h ht
    exact ⟨x, hx, le_of_lt hv⟩
  · unfold Below at hy
    obtain ⟨x, hx, hv⟩ := (lows_attained w h).mpr (by grind)
    exact ⟨x, hx, by grind⟩

/-- The values of a weighted sum over a nonempty box are exactly the members of `span`. -/
theorem span_iff (w : Vec n R) {b : Vec n (Range R)} {p : Vec n R} (h : Box b p) (y : R) :
    (∃ x, Box b x ∧ dot w x = y) ↔ (span w b).Has y := by
  unfold span Range.Has
  simp only [above_neg]
  constructor
  · rintro ⟨x, hx, rfl⟩
    refine ⟨lows_below w hx, ?_⟩
    rw [← dot_neg]
    exact lows_below _ hx
  · intro ⟨hl, hu⟩
    obtain ⟨a, ha, hay⟩ := reach w h hl
    obtain ⟨c, hc, hcy⟩ := reach _ h hu
    rw [dot_neg] at hcy
    by_cases he : dot w a = y
    · exact ⟨a, ha, he⟩
    obtain ⟨s, h0, h1, hs⟩ :=
      share (e := y - dot w a) (d := dot w c - y) (by grind) (by grind)
    refine ⟨path a c s, fun i => ?_, ?_⟩
    · have := has_weak (ha i)
      exact convex this.1 this.2 (hc i) h0 h1
    · rw [dot_path]
      grind

/-- The values of `k + eval ts x` over a nonempty box are exactly the members of `image`. -/
theorem image_iff (k : R) (ts : List (Term n R)) {b : Vec n (Range R)} {p : Vec n R}
    (h : Box b p) (y : R) :
    (∃ x, Box b x ∧ k + eval ts x = y) ↔ (image k ts b).Has y := by
  have hs := span_iff (collect ts) h (y - k)
  have e : (image k ts b).Has y ↔ (span (collect ts) b).Has (y - k) := by
    unfold image Range.Has Below Above End.shift
    grind
  rw [e, ← hs]
  simp only [eval_collect]
  constructor <;> exact fun ⟨x, hx, hv⟩ => ⟨x, hx, by grind⟩

def Range.ok (r : Range R) : Bool :=
  decide (r.lo.val < r.hi.val) || (r.lo.shut && r.hi.shut && !decide (r.hi.val < r.lo.val))

theorem ok_iff (r : Range R) : r.ok = true ↔ ∃ x, r.Has x := by
  constructor
  · intro h
    by_cases hr : r.lo.val < r.hi.val
    · refine ⟨(r.lo.val + r.hi.val) / 2, ?_⟩
      unfold Range.Has Below Above
      grind
    · refine ⟨r.lo.val, ?_⟩
      unfold Range.ok at h
      unfold Range.Has Below Above
      grind
  · rintro ⟨x, h⟩
    unfold Range.Has Below Above at h
    unfold Range.ok
    grind

theorem box_iff (b : Vec n (Range R)) : (∀ i, (b i).ok = true) ↔ ∃ x, Box b x := by
  simp only [ok_iff]
  exact Classical.skolem

private def recip (d : Range R) : Range R :=
  ⟨⟨d.hi.val⁻¹, d.hi.shut⟩, ⟨d.lo.val⁻¹, d.lo.shut⟩⟩

/-- The least end of `x / z` for `x` with lower end `e` and `z` in a positive range `d`. -/
def End.over (e : End R) (d : Range R) : End R :=
  let l := low e.val (recip d)
  ⟨l.val, e.shut && l.shut⟩

def Range.over (r d : Range R) : Range R := ⟨r.lo.over d, (r.hi.neg.over d).neg⟩

/-- The range of `x / z`, with `none` for a denominator range that is not bounded away from zero. -/
def quotient (r d : Range R) : Option (Range R) :=
  if 0 < d.lo.val then some (r.over d)
  else if d.hi.val < 0 then some (r.neg.over d.neg) else none

private theorem over_below (e : End R) {d : Range R} (h0 : 0 < d.lo.val)
    (h1 : d.lo.val ≤ d.hi.val) (y : R) :
    Below ⟨e.val + (low (-y) d).val, e.shut && (low (-y) d).shut⟩ 0 ↔ Below (e.over d) y := by
  have h2 : 0 < d.hi.val := by grind
  have a1 := mul_inv_lt_iff_lt_mul e.val y h0
  have a2 := lt_mul_inv_iff_mul_lt y e.val h0
  have b1 := mul_inv_lt_iff_lt_mul e.val y h2
  have b2 := lt_mul_inv_iff_mul_lt y e.val h2
  have p1 := fun h : 0 < y => mul_pos h h0
  have p2 := fun h : 0 < y => mul_pos h h2
  have p3 := fun h : y < 0 => mul_neg_of_neg_of_pos h h0
  have p4 := fun h : y < 0 => mul_neg_of_neg_of_pos h h2
  unfold End.over Below low recip
  grind

private theorem over_iff {r d : Range R} {p q : R} (hp : r.Has p) (hq : d.Has q)
    (h0 : 0 < d.lo.val) (y : R) :
    (∃ x z, r.Has x ∧ d.Has z ∧ x / z = y) ↔ (r.over d).Has y := by
  let w : Vec 2 R := fun i => if i = 0 then 1 else -y
  let b : Vec 2 (Range R) := fun i => if i = 0 then r else d
  have hb : Box b fun i => if i = 0 then p else q := by
    intro i
    simp only [b]
    split <;> assumption
  have hs := span_iff w hb 0
  have h1 := le_trans (has_weak hq).1 (has_weak hq).2
  have e1 := over_below r.lo h0 h1 y
  have e2 := over_below r.hi.neg h0 h1 (-y)
  have e : (span w b).Has 0 ↔ (r.over d).Has y := by
    unfold span Range.Has Range.over
    simp only [above_neg]
    rw [← e1, ← e2]
    simp only [lows, total, w, b, Fin.forall_fin_two]
    unfold low Below End.neg
    grind
  rw [← e, ← hs]
  constructor
  · rintro ⟨x, z, hx, hz, hv⟩
    refine ⟨fun i => if i = 0 then x else z, fun i => ?_, ?_⟩
    · simp only [b]
      split <;> assumption
    · have := (has_weak hz).1
      simp [dot, total, w]
      grind
  · rintro ⟨v, hv, h⟩
    refine ⟨v 0, v 1, hv 0, hv 1, ?_⟩
    have := (has_weak (hv 1)).1
    simp [dot, total, w, b] at h this
    grind

/-- Independent members of two nonempty ranges have exactly the ratios in `quotient`. -/
theorem quotient_iff {r d t : Range R} (hr : r.ok = true) (hd : d.ok = true)
    (ht : quotient r d = some t) (y : R) :
    (∃ x z, r.Has x ∧ d.Has z ∧ x / z = y) ↔ t.Has y := by
  obtain ⟨p, hp⟩ := (ok_iff r).mp hr
  obtain ⟨q, hq⟩ := (ok_iff d).mp hd
  unfold quotient at ht
  split at ht
  · rename_i h0
    cases ht
    exact over_iff hp hq h0 y
  split at ht
  · rename_i h0
    cases ht
    rw [← over_iff (r := r.neg) (d := d.neg) (p := -p) (q := -q) ?_ ?_ ?_ y]
    · constructor <;> rintro ⟨x, z, hx, hz, hv⟩ <;> refine ⟨-x, -z, ?_, ?_, ?_⟩
      all_goals first | (rw [neg_has]; grind) | (rw [neg_has] at *; assumption) | grind
    · rwa [neg_has, AddCommGroup.neg_neg]
    · rwa [neg_has, AddCommGroup.neg_neg]
    · unfold Range.neg End.neg
      grind
  · cases ht

/-- Two sums over separate sources: their ratios are exactly the members of one range. -/
theorem ratio_iff (k l : R) (ts : List (Term n R)) (us : List (Term m R))
    {b : Vec n (Range R)} {c : Vec m (Range R)} {t : Range R}
    (hb : ∀ i, (b i).ok = true) (hc : ∀ i, (c i).ok = true)
    (ht : quotient (image k ts b) (image l us c) = some t) (y : R) :
    (∃ x z, Box b x ∧ Box c z ∧ (k + eval ts x) / (l + eval us z) = y) ↔ t.Has y := by
  obtain ⟨p, hp⟩ := (box_iff b).mp hb
  obtain ⟨q, hq⟩ := (box_iff c).mp hc
  have hr := (ok_iff _).mpr ⟨_, (image_iff k ts hp _).mp ⟨p, hp, rfl⟩⟩
  have hd := (ok_iff _).mpr ⟨_, (image_iff l us hq _).mp ⟨q, hq, rfl⟩⟩
  rw [← quotient_iff hr hd ht y]
  constructor
  · rintro ⟨x, z, hx, hz, hv⟩
    exact ⟨_, _, (image_iff k ts hp _).mp ⟨x, hx, rfl⟩,
      (image_iff l us hq _).mp ⟨z, hz, rfl⟩, hv⟩
  · rintro ⟨_, _, hx, hz, hv⟩
    obtain ⟨x, bx, rfl⟩ := (image_iff k ts hp _).mpr hx
    obtain ⟨z, bz, rfl⟩ := (image_iff l us hq _).mpr hz
    exact ⟨x, z, bx, bz, hv⟩

end Field
end Spike.Affine
