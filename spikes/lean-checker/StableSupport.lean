import Covariance

open Lean.Grind Std
namespace Spike.Linear

variable {n p : Nat} {R : Type} [CommRing R]

/-- `(z·z)` for `z = A(us − vt)`. -/
private theorem pencil {m : Nat} (A : Mat m p R) (u v : Vec p R) (s t : R) :
    let c := diff (fun i => u i * s) (fun i => v i * t)
    dot (mv A c) (mv A c) = s*s * dot (mv A u) (mv A u) - 2*s*t * dot (mv A u) (mv A v)
      + t*t * dot (mv A v) (mv A v) := by
  have scale (x : Vec p R) (r : R) : mv A (fun i => x i * r) = fun i => mv A x i * r :=
    funext fun _ => dot_scale _ _ _
  intro c
  have right (z : Vec m R) : dot (mv A c) z = dot (mv A u) z * s - dot (mv A v) z * t := by
    rw [mv_diff, scale, scale, dot_diff, dot_comm _ z, dot_scale, dot_comm _ z, dot_scale,
      dot_comm z, dot_comm z]
  rw [right, dot_comm _ (mv A c), dot_comm _ (mv A c), right, right, dot_comm (mv A v) (mv A u)]
  grind

section Ordered
variable [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

/-- A nonnegative binary quadratic form has a nonnegative determinant. -/
private theorem determinant {a b c : R} (h : ∀ s t : R, 0 ≤ s*s*a - 2*s*t*c + t*t*b) :
    0 ≤ a ∧ 0 ≤ b ∧ c*c ≤ a*b := by
  have ha : 0 ≤ a := by have := h 1 0; grind
  have hb : 0 ≤ b := by have := h 0 1; grind
  refine ⟨ha, hb, ?_⟩
  rcases lt_trichotomy 0 b with pos | zero | neg
  · have := h b c
    exact le_of_scaled pos (by grind)
  · subst zero
    have := h c (a+1)
    have := OrderedRing.mul_nonneg (square_nonneg c) ha
    have := square_nonneg c
    grind
  · grind

private theorem mean {a b c : R} (ha : 0 ≤ a) (hb : 0 ≤ b) (h : c*c ≤ a*b) : 2*c ≤ a+b := by
  rcases lt_trichotomy (2*c) (a+b) with lt | eq | gt
  · exact le_of_lt lt
  · exact le_of_eq eq
  · have := OrderedRing.mul_pos (show 0 < 2*c - (a+b) by grind) (show 0 < 2*c + (a+b) by grind)
    have := square_nonneg (a-b)
    grind

/-- Subadditivity of the discriminant of `x ↦ x₁ − m x₂` over two nonnegative forms. -/
private theorem discriminant {a₁ a₂ a₃ b₁ b₂ b₃ m : R} (hm : 0 ≤ m)
    (a : 0 ≤ a₁ ∧ 0 ≤ a₂ ∧ a₃*a₃ ≤ a₁*a₂) (b : 0 ≤ b₁ ∧ 0 ≤ b₂ ∧ b₃*b₃ ≤ b₁*b₂) :
    let d := (b₁ - m*b₂) - (a₁ - m*a₂)
    let s := (a₁+b₁) - m*(a₂+b₂)
    d*d ≤ s*s + 4*m*((a₁+b₁)*(a₂+b₂) - (a₃+b₃)*(a₃+b₃)) := by
  intro d s
  obtain ⟨ha₁, ha₂, ha₃⟩ := a
  obtain ⟨hb₁, hb₂, hb₃⟩ := b
  have hab₁ := OrderedRing.mul_nonneg ha₁ hb₁
  have hab₂ := OrderedRing.mul_nonneg ha₂ hb₂
  have hmm := square_nonneg m
  have cross : (m*(a₃*b₃))*(m*(a₃*b₃)) ≤ (a₁*b₁)*(m*m*(a₂*b₂)) := by
    have x := OrderedRing.mul_nonneg (square_nonneg b₃) (show 0 ≤ a₁*a₂ - a₃*a₃ by grind)
    have y := OrderedRing.mul_nonneg (OrderedRing.mul_nonneg ha₁ ha₂) (show 0 ≤ b₁*b₂ - b₃*b₃ by grind)
    have := OrderedRing.mul_nonneg hmm (show 0 ≤ (a₁*a₂)*(b₁*b₂) - (a₃*a₃)*(b₃*b₃) by grind)
    grind
  have := mean hab₁ (OrderedRing.mul_nonneg hmm hab₂) cross
  have := OrderedRing.mul_nonneg hm (show 0 ≤ a₁*a₂ - a₃*a₃ by grind)
  have := OrderedRing.mul_nonneg hm (show 0 ≤ b₁*b₂ - b₃*b₃ by grind)
  grind

/-- **Leverage comparison error.** Write `T = V(q) − m V(x)` for the comparison computed from the
factor and `D = h(q) − m h(x)` for the exact one. Then `(T − (1−k²)D)² ≤ k²(T² + 4m·det)`, where
`det` is the Gram determinant of `Uᵀq` and `Uᵀx`. It vanishes for parallel rows, whose comparison
`T` therefore decides at any `k`. -/
theorem comparison_error {X : Mat n p R} {B U : Mat p p R} {k m : R} (inv : RightInverse X B)
    (near : ∀ z, (1-k) * leverage B z ≤ factorCovariance U z z ∧
      factorCovariance U z z ≤ (1+k) * leverage B z)
    (hk : 0 ≤ k) (small : k < 1) (hm : 0 ≤ m) (q x : Vec p R) :
    let V := factorCovariance U
    let T := V q q - m * V x x
    let E := T - (1 - k*k) * (leverage B q - m * leverage B x)
    E*E ≤ k*k * (T*T + 4*m*(V q q * V x x - V q x * V q x)) := by
  intro V T E
  have exact_form (s t : R) := pencil (matmul X B) q x s t
  have stored_form (s t : R) := pencil (tr U) q x s t
  simp only [← covariance_identity inv] at exact_form
  change ∀ s t, leverage B _ = s*s * leverage B q - 2*s*t * covariance B q x + t*t * leverage B x at exact_form
  change ∀ s t, V _ _ = s*s * V q q - 2*s*t * V q x + t*t * V x x at stored_form
  have upper := determinant (a := (1+k) * leverage B q - V q q) (b := (1+k) * leverage B x - V x x)
    (c := (1+k) * covariance B q x - V q x) fun s t => by
      have := (near (diff (fun i => q i * s) fun i => x i * t)).2
      rw [exact_form] at this
      change V _ _ ≤ _ at this
      rw [stored_form] at this
      grind
  have lower := determinant (a := V q q - (1-k) * leverage B q) (b := V x x - (1-k) * leverage B x)
    (c := V q x - (1-k) * covariance B q x) fun s t => by
      have := (near (diff (fun i => q i * s) fun i => x i * t)).1
      rw [exact_form] at this
      change _ ≤ V _ _ at this
      rw [stored_form] at this
      grind
  have scaled {a b c r : R} (hr : 0 ≤ r) (h : 0 ≤ a ∧ 0 ≤ b ∧ c*c ≤ a*b) :
      0 ≤ r*a ∧ 0 ≤ r*b ∧ (r*c)*(r*c) ≤ (r*a)*(r*b) := by
    refine ⟨OrderedRing.mul_nonneg hr h.1, OrderedRing.mul_nonneg hr h.2.1, ?_⟩
    have := OrderedRing.mul_nonneg (square_nonneg r) (show 0 ≤ a*b - c*c by grind)
    grind
  have key := discriminant hm (scaled (show 0 ≤ 1-k by grind) upper) (scaled (show 0 ≤ 1+k by grind) lower)
  simp only at key
  simp only [E, T]
  generalize leverage B q = hq at *
  generalize leverage B x = hx at *
  generalize V q q = a at *
  generalize V x x = b at *
  generalize V q x = c at *
  generalize covariance B q x = d at *
  clear upper lower exact_form stored_form near
  refine le_of_scaled (c := 4) (by grind) ?_
  grind

/-- The factor `T` decides the sign of `D` once its square exceeds the error. -/
private theorem decide_sign {k T D S : R} (h : (T - (1-k*k)*D)*(T - (1-k*k)*D) ≤ k*k*(T*T) + S)
    (small : 0 < 1 - k*k) :
    (T ≤ 0 → S ≤ (1-k*k)*(T*T) → D ≤ 0) ∧ (0 < T → S < (1-k*k)*(T*T) → 0 < D) := by
  constructor
  · intro ht hs
    refine not_lt.mp fun pos => ?_
    have hd := OrderedRing.mul_pos small pos
    have := OrderedRing.mul_pos hd hd
    have := OrderedRing.mul_nonneg (show 0 ≤ -T by grind) (le_of_lt hd)
    grind
  · intro ht hs
    refine not_le.mp fun neg => ?_
    have hd := OrderedRing.mul_nonneg (le_of_lt small) (show 0 ≤ -D by grind)
    have := square_nonneg ((1-k*k)*D)
    have := OrderedRing.mul_nonneg (le_of_lt ht) hd
    grind

end Ordered

inductive Support where
  | within
  | beyond
  | unresolved
  deriving DecidableEq, Repr

/-- Enclosures of `V(q) = (Uᵀq)·(Uᵀq)` and of `(Uᵀq)·(Uᵀx)` for each training row `x`. -/
structure RowQuery (n : Nat) where
  value : Interval
  cross : Vec n Interval

/-- Reported values with an absolute rounding error of at most `r`. -/
def RowQuery.rounded (v : Rat) (c : Vec n Rat) (r : Rat) : RowQuery n :=
  ⟨⟨v-r, v+r⟩, fun i => ⟨c i - r, c i + r⟩⟩

def RowQuery.exact (X : Mat n p Rat) (U : Mat p p Rat) (q : Vec p Rat) : RowQuery n :=
  .rounded (factorCovariance U q q) (fun i => factorCovariance U q (X i)) 0

/-- The point of an interval nearest zero. -/
def least (i : Interval) : Rat := if 0 < i.lo then i.lo else if i.hi < 0 then i.hi else 0

/-- The scaled discriminant error `4mk²·det` for a training row of factor value `y`. -/
def spread (k m : Rat) (v c : Interval) (y : Rat) : Rat :=
  4 * m * (k*k) * (v.hi * y - least c * least c)

def rowWithin (k m : Rat) (v c : Interval) (y : Rat) : Bool :=
  let t := v.hi - m*y
  decide (t ≤ 0 ∧ spread k m v c y ≤ (1-k*k)*(t*t))

def rowBeyond (k m : Rat) (v c : Interval) (y : Rat) : Bool :=
  let t := v.lo - m*y
  decide (0 < t ∧ spread k m v c y < (1-k*k)*(t*t))

/-- Compare a query with the largest training leverage, allowing the relative slack `s`. -/
def support (X : Mat n p Rat) (U : Mat p p Rat) (k s : Rat) (Q : RowQuery n) : Support :=
  if covarianceCheck X U k ∧ 0 ≤ s then
    let y := Vector.ofFn fun i => factorCovariance U (X i) (X i)
    if ∃ i, rowWithin k (1+s) Q.value (Q.cross i) y[i] then .within
    else if 0 < n ∧ ∀ i, rowBeyond k (1+s) Q.value (Q.cross i) y[i] then .beyond
    else .unresolved
  else .unresolved

private theorem same_row (k s y : Rat) (hk : 0 ≤ k) (small : k < 1) (hs : 0 ≤ s) (hy : 0 ≤ y) :
    rowWithin k (1+s) ⟨y-0, y+0⟩ ⟨y-0, y+0⟩ y := by
  have flat : least ⟨y-0, y+0⟩ = y := by
    unfold least
    simp only
    split
    · grind
    · split <;> grind
  have gap := OrderedRing.mul_nonneg hk (show 0 ≤ 1 - k by grind)
  have := OrderedRing.mul_nonneg hs hy
  have gap : 0 ≤ 1 - k*k := by grind
  have none : spread k (1+s) ⟨y-0, y+0⟩ ⟨y-0, y+0⟩ y = 0 := by
    unfold spread
    rw [flat]
    grind
  unfold rowWithin
  rw [none]
  refine decide_eq_true ⟨?_, OrderedRing.mul_nonneg gap (square_nonneg _)⟩
  change y + 0 - (1+s)*y ≤ 0
  grind

/-- Every tested row is within the region for any accepted factor, including at zero slack. -/
theorem support_tested (X : Mat n p Rat) (U : Mat p p Rat) (k s : Rat) (ok : covarianceCheck X U k)
    (hs : 0 ≤ s) (i : Fin n) : support X U k s (.exact X U (X i)) = .within := by
  obtain ⟨norm, small⟩ := (covarianceCheck_iff X U k).mp ok
  unfold support
  rw [ite_eq_left ⟨ok, hs⟩]
  simp only [Fin.getElem_fin, Vector.getElem_ofFn]
  exact ite_eq_left ⟨i, same_row k s _ (le_trans (rowNorm_nonneg _) norm) small hs (squares _).1⟩

section Sound
variable [LE R] [LT R]

theorem support_inverse (e : Embedding R) (X : Mat n p Rat) (U : Mat p p Rat) (k s : Rat) (Q : RowQuery n)
    (h : support X U k s Q ≠ .unresolved) :
    ∃ B : Mat p p Rat, RightInverse (liftM e.cast X) (liftM e.cast B) :=
  covarianceCheck_inverse e X U k (Classical.byContradiction fun no => h (by simp [support, no]))

def Encloses (e : Embedding R) (i : Interval) (x : R) : Prop := e.cast i.lo ≤ x ∧ x ≤ e.cast i.hi

/-- What a query's enclosures must satisfy. Its coordinates can be irrational. -/
def RowQuery.Holds (e : Embedding R) (X : Mat n p Rat) (U : Mat p p Rat) (Q : RowQuery n) (q : Vec p R) : Prop :=
  Encloses e Q.value (factorCovariance (liftM e.cast U) q q) ∧
    ∀ i, Encloses e (Q.cross i) (factorCovariance (liftM e.cast U) q (liftM e.cast X i))

theorem cast_factor (e : Embedding R) (U : Mat p p Rat) (u v : Vec p Rat) :
    e.cast (factorCovariance U u v) =
      factorCovariance (liftM e.cast U) (liftV e.cast u) (liftV e.cast v) := by
  unfold factorCovariance
  rw [cast_dot, cast_mv, cast_mv]
  rfl

variable [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

theorem RowQuery.exact_holds (e : Embedding R) (X : Mat n p Rat) (U : Mat p p Rat) (q : Vec p Rat) :
    (RowQuery.exact X U q).Holds e X U (liftV e.cast q) := by
  have point (a : Rat) : Encloses e ⟨a-0, a+0⟩ (e.cast a) := by
    simp only [Encloses, e.sub, e.add, e.zero]
    grind
  refine ⟨?_, fun i => ?_⟩
  · rw [← cast_factor]
    exact point _
  · change Encloses e _ (factorCovariance _ _ (liftV e.cast (X i)))
    rw [← cast_factor]
    exact point _

private theorem least_sound (e : Embedding R) {i : Interval} {w : R} (h : Encloses e i w) :
    e.cast (least i) * e.cast (least i) ≤ w*w := by
  obtain ⟨lo, hi⟩ := h
  unfold least
  split
  · have pos := e.lt ‹0 < i.lo›
    rw [e.zero] at pos
    have := OrderedRing.mul_nonneg (show 0 ≤ w - e.cast i.lo by grind) (show 0 ≤ w + e.cast i.lo by grind)
    grind
  · split
    · have neg := e.lt ‹i.hi < 0›
      rw [e.zero] at neg
      have := OrderedRing.mul_nonneg (show 0 ≤ e.cast i.hi - w by grind)
        (show 0 ≤ -(w + e.cast i.hi) by grind)
      grind
    · have := square_nonneg w
      rw [e.zero]
      grind

theorem row_sound (e : Embedding R) {X : Mat n p Rat} {U : Mat p p Rat} {k s : Rat}
    (ok : covarianceCheck X U k) (hs : 0 ≤ s) {B : Mat p p R} (inv : RightInverse (liftM e.cast X) B)
    (x : Vec p Rat) (q : Vec p R) {v c : Interval}
    (hv : Encloses e v (factorCovariance (liftM e.cast U) q q))
    (hc : Encloses e c (factorCovariance (liftM e.cast U) q (liftV e.cast x))) :
    (rowWithin k (1+s) v c (factorCovariance U x x) →
      leverage B q ≤ (1 + e.cast s) * leverage B (liftV e.cast x)) ∧
    (rowBeyond k (1+s) v c (factorCovariance U x x) →
      (1 + e.cast s) * leverage B (liftV e.cast x) < leverage B q) := by
  obtain ⟨norm, small⟩ := (covarianceCheck_iff X U k).mp ok
  have hk := e.le (le_trans (rowNorm_nonneg _) norm)
  have hk₁ := e.lt small
  have hs := e.le hs
  rw [e.zero] at hk hs
  rw [e.one] at hk₁
  have key := comparison_error (m := 1 + e.cast s) inv (covarianceCheck_sound e X U k ok inv).1
    hk hk₁ (by grind) q (liftV e.cast x)
  have away := least_sound e hc
  have hy : 0 ≤ factorCovariance (liftM e.cast U) (liftV e.cast x) (liftV e.cast x) := (squares _).1
  obtain ⟨lo, hi⟩ := hv
  have four : e.cast 4 = 4 := by
    rw [show (4 : Rat) = 1+1+1+1 by grind]
    simp only [e.add, e.one]
    grind
  have gap : 0 < 1 - e.cast k * e.cast k := by
    have := OrderedRing.mul_nonneg hk (show 0 ≤ 1 - e.cast k by grind)
    grind
  simp only at key
  simp only [rowWithin, rowBeyond, decide_eq_true_eq]
  have cast_y := cast_factor e U x x
  generalize factorCovariance U x x = y at *
  rw [← cast_y] at key hy
  generalize factorCovariance (liftM e.cast U) q q = a at *
  generalize factorCovariance (liftM e.cast U) q (liftV e.cast x) = w at *
  generalize leverage B q = hq at *
  generalize leverage B (liftV e.cast x) = hx at *
  let S := 4 * (1 + e.cast s) * (e.cast k * e.cast k) * (a * e.cast y - w*w)
  have weight : 0 ≤ 4 * (1 + e.cast s) * (e.cast k * e.cast k) :=
    OrderedRing.mul_nonneg (by grind) (square_nonneg _)
  have error : S ≤ e.cast (spread k (1+s) v c y) := by
    have := OrderedRing.mul_nonneg (show 0 ≤ e.cast v.hi - a by grind) hy
    have := OrderedRing.mul_nonneg weight (show 0 ≤ (e.cast v.hi * e.cast y -
      e.cast (least c) * e.cast (least c)) - (a * e.cast y - w*w) by grind)
    simp only [S, spread, e.mul, e.sub, e.add, e.one, four]
    grind
  have sign := decide_sign (k := e.cast k) (T := a - (1 + e.cast s) * e.cast y)
    (D := hq - (1 + e.cast s) * hx) (S := S) (by simp only [S]; grind) gap
  constructor
  · rintro ⟨ht, hr⟩
    have ht := e.le ht
    have hr := e.le hr
    simp only [e.mul, e.sub, e.add, e.one, e.zero] at ht hr
    let t := e.cast v.hi - (1 + e.cast s) * e.cast y
    let T := a - (1 + e.cast s) * e.cast y
    have := OrderedRing.mul_nonneg (show 0 ≤ t - T by grind) (show 0 ≤ -(t + T) by grind)
    have := OrderedRing.mul_nonneg (le_of_lt gap) (show 0 ≤ T*T - t*t by grind)
    have := sign.1 (by grind) (by grind)
    grind
  · rintro ⟨ht, hr⟩
    have ht := e.lt ht
    have hr := e.lt hr
    simp only [e.mul, e.sub, e.add, e.one, e.zero] at ht hr
    let t := e.cast v.lo - (1 + e.cast s) * e.cast y
    let T := a - (1 + e.cast s) * e.cast y
    have := OrderedRing.mul_nonneg (show 0 ≤ T - t by grind) (show 0 ≤ t + T by grind)
    have := OrderedRing.mul_nonneg (le_of_lt gap) (show 0 ≤ T*T - t*t by grind)
    have := sign.2 (by grind) (by grind)
    grind

variable [DecidableLE R]

omit [LT R] [LawfulOrderLT R] [OrderedRing R] in
private theorem largest_attained {n : Nat} (f : Vec n R) (some : 0 < n) (h : ∀ i, 0 ≤ f i) :
    ∃ i, largest f = f i := by
  induction n with
  | zero => exact absurd some (Nat.lt_irrefl 0)
  | succ n ih =>
    simp only [largest]
    split
    · rename_i le
      cases n with
      | zero => exact ⟨0, le_antisymm (h 0) le⟩
      | succ n =>
        obtain ⟨i, hi⟩ := ih (fun i => f i.succ) (Nat.succ_pos n) fun i => h i.succ
        exact ⟨i.succ, hi⟩
    · exact ⟨0, rfl⟩

/-- The largest exact leverage of a training row. -/
def maxLeverage (e : Embedding R) (X : Mat n p Rat) (B : Mat p p R) : R :=
  largest fun i => leverage B (liftM e.cast X i)

/-- **Support decision.** A decision other than `unresolved` states the exact comparison
`h(q) ≤ (1+s) max h(x)` or its negation, for any inverse `B` of the exact Gram matrix and any query
row in an ordered extension of the rationals that the enclosures hold for. `support_inverse`
supplies such a `B`. -/
theorem support_sound (e : Embedding R) (X : Mat n p Rat) (U : Mat p p Rat) (k s : Rat) (Q : RowQuery n)
    (q : Vec p R) (holds : Q.Holds e X U q) {B : Mat p p R} (inv : RightInverse (liftM e.cast X) B) :
    (support X U k s Q = .within → leverage B q ≤ (1 + e.cast s) * maxLeverage e X B) ∧
    (support X U k s Q = .beyond → (1 + e.cast s) * maxLeverage e X B < leverage B q) := by
  have nonneg (i : Fin n) : 0 ≤ leverage B (liftM e.cast X i) := by
    rw [leverage_identity inv]
    exact (squares _).1
  unfold support
  split
  · rename_i pass
    obtain ⟨ok, hs⟩ := pass
    have row (i : Fin n) := row_sound e ok hs inv (X i) q holds.1 (holds.2 i)
    have slack := e.le hs
    rw [e.zero] at slack
    simp only [Fin.getElem_fin, Vector.getElem_ofFn]
    split
    · rename_i found
      obtain ⟨i, hi⟩ := found
      refine ⟨fun _ => ?_, nofun⟩
      have top : leverage B (liftM e.cast X i) ≤ maxLeverage e X B :=
        (largest_le_iff (fun i => leverage B (liftM e.cast X i)) (largest_nonneg _)).mp (le_refl _) i
      have := OrderedRing.mul_nonneg (show 0 ≤ 1 + e.cast s by grind)
        (show 0 ≤ maxLeverage e X B - leverage B (liftM e.cast X i) by grind)
      have := (row i).1 hi
      change leverage B q ≤ (1 + e.cast s) * leverage B (liftM e.cast X i) at this
      grind
    · split
      · rename_i all
        refine ⟨nofun, fun _ => ?_⟩
        obtain ⟨i, hi⟩ := largest_attained _ all.1 nonneg
        unfold maxLeverage
        rw [hi]
        exact (row i).2 (all.2 i)
      · exact ⟨nofun, nofun⟩
  · exact ⟨nofun, nofun⟩

/-- For a rational query row the factor values are computed exactly, so no rounding bound is assumed. -/
theorem support_exact_sound (e : Embedding R) (X : Mat n p Rat) (U : Mat p p Rat) (k s : Rat)
    (q : Vec p Rat) {B : Mat p p R} (inv : RightInverse (liftM e.cast X) B) :
    (support X U k s (.exact X U q) = .within →
      leverage B (liftV e.cast q) ≤ (1 + e.cast s) * maxLeverage e X B) ∧
    (support X U k s (.exact X U q) = .beyond →
      (1 + e.cast s) * maxLeverage e X B < leverage B (liftV e.cast q)) :=
  support_sound e X U k s _ _ (RowQuery.exact_holds e X U q) inv

end Sound
end Spike.Linear
