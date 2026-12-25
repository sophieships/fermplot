import Covariance

open Lean.Grind Std
namespace Spike.Linear

variable {n p : Nat} {R : Type} [CommRing R]

/-- `Xᵀ(y − Xb)`, which vanishes exactly at a least-squares solution. -/
def gradient (X : Mat n p R) (y : Vec n R) (b : Vec p R) : Vec p R := mv (tr X) (diff y (mv X b))

def LeastSquares [LE R] (X : Mat n p R) (y : Vec n R) (b : Vec p R) : Prop :=
  ∀ c, rss X y b ≤ rss X y c

theorem gradient_step {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B)
    (y : Vec n R) (b : Vec p R) : mv B (gradient X y b) = diff (beta X B y) b := by
  apply unique_solution inv
  rw [inv, mv_diff, beta, inv, gradient, mv_diff, gram_action]

/-- The excess residual of any coefficients is the leverage of their gradient. -/
theorem excess_identity {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B)
    (y : Vec n R) (b : Vec p R) :
    rss X y b - rss X y (beta X B y) = leverage B (gradient X y b) := by
  let r := diff y (mv X b)
  let v := mv X (diff (beta X B y) b)
  have residual : diff y (mv X (beta X B y)) = diff r v := by
    funext i
    simp only [r, v, mv_diff, diff]
    grind
  have flat : dot (diff r v) v = 0 := by
    rw [← residual, dot_diff, adjoint, adjoint X (mv X _), ← gram_action, beta, inv]
    grind
  rw [leverage_identity inv, gradient_step inv]
  change dot r r - dot (diff y (mv X (beta X B y))) (diff y (mv X (beta X B y))) = dot v v
  rw [residual, dot_diff r v (diff r v), dot_comm r (diff r v), dot_comm v (diff r v), flat,
    dot_diff r v r, dot_comm v r]
  rw [dot_diff r v v] at flat
  grind

theorem query_identity {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B)
    (y : Vec n R) (b q : Vec p R) :
    dot q (beta X B y) - dot q b = covariance B q (gradient X y b) := by
  rw [covariance, gradient_step inv, dot_comm q (diff _ _), dot_diff, dot_comm q, dot_comm q]

private theorem residual_shifted (X : Mat n p R) (y : Vec n R) (b u : Vec p R) :
    diff (fun i => y i + mv X u i) (mv X b) = diff y (mv X (diff b u)) := by
  rw [mv_diff]
  funext i
  simp only [diff]
  grind

/-- Moving the response by a combination of the columns moves the coefficients and nothing else. -/
theorem shifted (X : Mat n p R) (y : Vec n R) (b u : Vec p R) :
    rss X (fun i => y i + mv X u i) b = rss X y (diff b u) := by
  rw [rss, residual_shifted]
  rfl

/-- The gradient, and so every bound built from it, is the same for the moved response. -/
theorem gradient_shifted (X : Mat n p R) (y : Vec n R) (b u : Vec p R) :
    gradient X (fun i => y i + mv X u i) b = gradient X y (diff b u) := by
  rw [gradient, residual_shifted]
  rfl

section Ordered
variable [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

theorem leastSquares_iff {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B)
    (y : Vec n R) (b : Vec p R) : LeastSquares X y b ↔ b = beta X B y := by
  constructor
  · intro h
    exact (least_squares inv y b).2 (le_antisymm (h _) (least_squares inv y b).1)
  · rintro rfl c
    exact (least_squares inv y c).1

omit [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R] in
theorem LeastSquares.unshift {X : Mat n p R} {y : Vec n R} {u b : Vec p R}
    (h : LeastSquares X (fun i => y i + mv X u i) b) : LeastSquares X y (diff b u) := by
  intro c
  have := h fun i => c i + u i
  rw [shifted, shifted] at this
  have back : diff (fun i => c i + u i) u = c := by
    funext i
    simp only [diff]
    grind
  rwa [back] at this

variable {X : Mat n p R} {B U : Mat p p R} {k : R}

/-- What an accepted factor guarantees about leverages and covariances. `covarianceCheck_sound`
proves it in every ordered extension. -/
def Calibrated (B U : Mat p p R) (k : R) : Prop :=
  (∀ q, (1-k) * leverage B q ≤ factorCovariance U q q ∧
    factorCovariance U q q ≤ (1+k) * leverage B q) ∧
  ∀ u v, let M := factorCovariance U u v - covariance B u v
    M*M ≤ k*k * (leverage B u * leverage B v)

/-- **Residual error.** The excess of a stored fit over the exact minimum is `‖Uᵀg‖²` within
the factors `1 ± k`. -/
theorem residual_error (inv : RightInverse X B) (near : Calibrated B U k) {y : Vec n R} {c : Vec p R}
    (best : LeastSquares X y c) (b : Vec p R) :
    let V := factorCovariance U (gradient X y b) (gradient X y b)
    (1-k) * (rss X y b - rss X y c) ≤ V ∧ V ≤ (1+k) * (rss X y b - rss X y c) := by
  rw [(leastSquares_iff inv y c).mp best, excess_identity inv]
  exact near.1 _

private theorem scaled_product {a s t S T M m : R} (ha : 0 ≤ a) (hs : 0 ≤ s) (ht : 0 ≤ t)
    (hS : a*s ≤ S) (hT : a*t ≤ T) (hm : 0 ≤ m) (hM : M*M ≤ m*(s*t)) :
    (a*M)*(a*M) ≤ m*(S*T) := by
  have one := OrderedRing.mul_nonneg (OrderedRing.mul_nonneg ha ha) (show 0 ≤ m*(s*t) - M*M by grind)
  have two := OrderedRing.mul_nonneg (OrderedRing.mul_nonneg ha hs) (show 0 ≤ T - a*t by grind)
  have hT' := le_trans (OrderedRing.mul_nonneg ha ht) hT
  have three := OrderedRing.mul_nonneg hT' (show 0 ≤ S - a*s by grind)
  have four := OrderedRing.mul_nonneg hm (show 0 ≤ S*T - a*s*(a*t) by grind)
  grind

/-- **Query error.** The first bound holds for the stored value `q·b`. The second holds for the
value after one refinement step `UUᵀg`, and is smaller by the factor `k`. -/
theorem query_error (inv : RightInverse X B) (near : Calibrated B U k) (small : k < 1)
    {y : Vec n R} {c : Vec p R} (best : LeastSquares X y c) (b q : Vec p R) :
    let g := gradient X y b
    let d := dot q b - dot q c
    let m := d + factorCovariance U q g
    let W := factorCovariance U q q * factorCovariance U g g
    ((1-k)*d)*((1-k)*d) ≤ W ∧ ((1-k)*m)*((1-k)*m) ≤ k*k*W := by
  intro g d m W
  have low (v : Vec p R) := (near.1 v).1
  have lev (v : Vec p R) : 0 ≤ leverage B v := by
    rw [leverage_identity inv]
    exact (squares _).1
  have step : d = -covariance B q g := by
    rw [← query_identity inv, ← (leastSquares_iff inv y c).mp best]
    grind
  have pos : 0 ≤ 1-k := by grind
  constructor
  · have cs := cauchy (mv (matmul X B) q) (mv (matmul X B) g)
    rw [← covariance_identity inv, ← covariance_identity inv, ← covariance_identity inv] at cs
    have := scaled_product (m := 1) pos (lev q) (lev g) (low q) (low g)
      (le_of_lt OrderedRing.zero_lt_one) (M := d) (by rw [step]; simp only [leverage, covariance] at *; grind)
    grind
  · have close := near.2 q g
    exact scaled_product pos (lev q) (lev g) (low q) (low g) (square_nonneg k)
      (by simp only [m, step] at *; grind)

/-- Every bound above is attained by one coefficient and the factor `t` in place of `1`, whose error
is `|1 − t²|`. `t² ≤ 1` attains the lower residual bound and both query bounds. `t² ≥ 1` attains the
upper residual bound, because `1 − k` below is then one plus the error. -/
theorem fit_error_attained (t : R) (y : Vec 1 R) (b q : Vec 1 R) :
    let X : Mat 1 1 R := unit
    let U : Mat 1 1 R := fun _ _ => t
    let k := 1 - t*t
    let g := gradient X y b
    let d := dot q b - dot q y
    let m := d + factorCovariance U q g
    let W := factorCovariance U q q * factorCovariance U g g
    LeastSquares X y y ∧ defect X U 0 0 = -k ∧
      factorCovariance U g g = (1-k) * (rss X y b - rss X y y) ∧
      ((1-k)*d)*((1-k)*d) = W ∧ ((1-k)*m)*((1-k)*m) = k*k*W := by
  refine ⟨fun c => ?_, ?_, ?_, ?_, ?_⟩
  · have zero : rss (unit : Mat 1 1 R) y y = 0 := by
      simp only [rss, diff, mv, dot, total, unit]
      grind
    rw [zero]
    exact (squares _).1
  all_goals
    simp only [defect, matmul, gram, rss, gradient, factorCovariance, diff, mv, tr, dot, total, unit]
    grind

end Ordered

section Check

/-- One claimed enclosure of the exact prediction or effect `q·b*`. -/
structure Query (p : Nat) where
  q : Vec p Rat
  value : Interval

/-- `S` contains every `x` with `(s(c − x))² ≤ m`, decided without a square root. -/
def encloses (S : Interval) (c s m : Rat) : Bool :=
  decide (S.lo ≤ c ∧ c ≤ S.hi ∧ m ≤ (s*(c - S.lo))*(s*(c - S.lo)) ∧ m ≤ (s*(S.hi - c))*(s*(S.hi - c)))

/-- `rss(b)` and `Uᵀg`, with every intermediate vector stored once. -/
def reduced (X : Mat n p Rat) (U : Mat p p Rat) (y : Vec n Rat) (b : Vec p Rat) :
    Rat × Vector Rat p :=
  let r := Vector.ofFn (diff y (mv X b))
  let g := Vector.ofFn (mv (tr X) fun i => r[i])
  (dot (fun i : Fin n => r[i]) (fun i : Fin n => r[i]), Vector.ofFn (mv (tr U) fun j => g[j]))

theorem reduced_eq (X : Mat n p Rat) (U : Mat p p Rat) (y : Vec n Rat) (b : Vec p Rat) :
    reduced X U y b = (rss X y b, Vector.ofFn (mv (tr U) (gradient X y b))) := by
  simp [reduced]
  exact ⟨rfl, rfl⟩

/-- Check a stored factor, a residual enclosure and any number of query enclosures for stored
coefficients `b`. No exact solution is needed. -/
def fitCheck (X : Mat n p Rat) (U : Mat p p Rat) (y : Vec n Rat) (b : Vec p Rat) (k : Rat)
    (S : Interval) (Q : List (Query p)) : Bool :=
  let (s, w) := reduced X U y b
  let v := dot (fun j : Fin p => w[j]) fun j : Fin p => w[j]
  covarianceCheck X U k && decide ((S.lo ≤ 0 ∨ v ≤ (1-k)*(s - S.lo)) ∧ (1+k)*(s - S.hi) ≤ v) &&
    Q.all fun a =>
      let z := Vector.ofFn (mv (tr U) a.q)
      encloses a.value (dot a.q b + dot (fun j : Fin p => z[j]) fun j : Fin p => w[j]) (1-k)
        (k*k*(dot (fun j : Fin p => z[j]) (fun j : Fin p => z[j]) * v))

theorem fitCheck_iff (X : Mat n p Rat) (U : Mat p p Rat) (y : Vec n Rat) (b : Vec p Rat) (k : Rat)
    (S : Interval) (Q : List (Query p)) :
    let g := gradient X y b
    let V := factorCovariance U g g
    fitCheck X U y b k S Q ↔ covarianceCheck X U k ∧
      ((S.lo ≤ 0 ∨ V ≤ (1-k)*(rss X y b - S.lo)) ∧ (1+k)*(rss X y b - S.hi) ≤ V) ∧
      ∀ a ∈ Q, encloses a.value (dot a.q b + factorCovariance U a.q g) (1-k)
        (k*k*(factorCovariance U a.q a.q * V)) := by
  simp [fitCheck, reduced_eq, factorCovariance, and_assoc]

private theorem encloses_sound {S : Interval} {c s m x : Rat} (hs : 0 < s) (ok : encloses S c s m)
    (h : (s*(c - x))*(s*(c - x)) ≤ m) : S.lo ≤ x ∧ x ≤ S.hi := by
  simp only [encloses, decide_eq_true_eq] at ok
  obtain ⟨lo, hi, left, right⟩ := ok
  have grow {a b : Rat} (ha : 0 ≤ a) (hb : a < b) : (s*a)*(s*a) < (s*b)*(s*b) := by
    have := OrderedRing.mul_pos (OrderedRing.mul_pos hs hs)
      (OrderedRing.mul_pos (show 0 < b - a by grind) (show 0 < b + a by grind))
    grind
  constructor
  · refine Classical.byContradiction fun out => ?_
    have := grow (a := c - S.lo) (b := c - x) (by grind) (by grind)
    grind
  · refine Classical.byContradiction fun out => ?_
    have := grow (a := S.hi - c) (b := x - c) (by grind) (by grind)
    grind

variable [LE R] [LT R] (e : Embedding R)

theorem beta_lift {X : Mat n p Rat} {B : Mat p p Rat} {C : Mat p p R} (inv : RightInverse X B)
    (lifted : RightInverse (liftM e.cast X) C) (y : Vec n Rat) :
    beta (liftM e.cast X) C (liftV e.cast y) = liftV e.cast (beta X B y) := by
  apply unique_solution lifted
  rw [beta, lifted, ← cast_gram, ← cast_mv, beta, inv, cast_mv]
  rfl

theorem cast_rss (X : Mat n p Rat) (y : Vec n Rat) (b : Vec p Rat) :
    e.cast (rss X y b) = rss (liftM e.cast X) (liftV e.cast y) (liftV e.cast b) := by
  rw [rss, cast_dot, cast_diff, cast_mv]
  rfl

variable [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

/-- **Error of a stored fit.** An accepted factor bounds the residual and every query for any
response, coefficients and query, including ones with irrational coordinates. -/
theorem covarianceCheck_fit {X : Mat n p Rat} {U : Mat p p Rat} {k : Rat}
    (ok : covarianceCheck X U k) {y : Vec n R} {c : Vec p R}
    (best : LeastSquares (liftM e.cast X) y c) (b : Vec p R) :
    let A := liftM e.cast X
    let F := liftM e.cast U
    let K := e.cast k
    let g := gradient A y b
    let V := factorCovariance F g g
    ((1-K) * (rss A y b - rss A y c) ≤ V ∧ V ≤ (1+K) * (rss A y b - rss A y c)) ∧
    ∀ q, let d := dot q b - dot q c
      let m := d + factorCovariance F q g
      let W := factorCovariance F q q * V
      ((1-K)*d)*((1-K)*d) ≤ W ∧ ((1-K)*m)*((1-K)*m) ≤ K*K*W := by
  obtain ⟨B, inv⟩ := covarianceCheck_inverse e X U k ok
  have near := covarianceCheck_sound e X U k ok inv
  have small := e.lt ((covarianceCheck_iff X U k).mp ok).2
  rw [e.one] at small
  exact ⟨residual_error inv near best b, query_error inv near small best b⟩

/-- An accepted factor leaves one exact solution. It is rational, and it moves with the response
by any combination `u` of the columns. -/
theorem covarianceCheck_solution {X : Mat n p Rat} {U : Mat p p Rat} {k : Rat}
    (ok : covarianceCheck X U k) (y : Vec n Rat) :
    ∃ s : Vec p Rat, LeastSquares X y s ∧ ∀ u c : Vec p R,
      LeastSquares (liftM e.cast X) (fun i => liftV e.cast y i + mv (liftM e.cast X) u i) c ↔
        diff c u = liftV e.cast s := by
  obtain ⟨B, inv⟩ : ∃ B, RightInverse X B := covarianceCheck_inverse rationals X U k ok
  obtain ⟨C, lifted⟩ := covarianceCheck_inverse e X U k ok
  refine ⟨beta X B y, (leastSquares_iff inv y _).mpr rfl, fun u c => ?_⟩
  rw [← beta_lift e inv lifted, ← leastSquares_iff lifted]
  refine ⟨LeastSquares.unshift, fun h d => ?_⟩
  rw [shifted, shifted]
  exact h _

/-- **Soundness.** Acceptance encloses the exact residual sum of squares and every listed query,
for the response the check read plus any combination `u` of the columns. -/
theorem fitCheck_sound {X : Mat n p Rat} {U : Mat p p Rat} {y : Vec n Rat} {b : Vec p Rat} {k : Rat}
    {S : Interval} {Q : List (Query p)} (ok : fitCheck X U y b k S Q) (u : Vec p R) {c : Vec p R} :
    let A := liftM e.cast X
    let Y := fun i => liftV e.cast y i + mv A u i
    LeastSquares A Y c →
    (e.cast S.lo ≤ rss A Y c ∧ rss A Y c ≤ e.cast S.hi) ∧
    ∀ a ∈ Q, let x := dot (liftV e.cast a.q) c - dot (liftV e.cast a.q) u
      e.cast a.value.lo ≤ x ∧ x ≤ e.cast a.value.hi := by
  intro A Y best
  obtain ⟨cov, ⟨low, high⟩, all⟩ := (fitCheck_iff X U y b k S Q).mp ok
  obtain ⟨s, exact_fit, moves⟩ := covarianceCheck_solution e cov y
  have move := (moves u c).mp best
  obtain ⟨⟨below, above⟩, query⟩ := covarianceCheck_fit rationals cov exact_fit b
  change (1-k) * (rss X y b - rss X y s) ≤ factorCovariance U (gradient X y b) (gradient X y b) at below
  change factorCovariance U (gradient X y b) (gradient X y b) ≤ (1+k) * (rss X y b - rss X y s) at above
  obtain ⟨bound, small⟩ := (covarianceCheck_iff X U k).mp cov
  have hk : 0 ≤ k := le_trans (rowNorm_nonneg _) bound
  have hk1 : 0 < 1 - k := by grind
  constructor
  · rw [shifted, move, ← cast_rss]
    constructor
    · apply e.le
      rcases low with low | low
      · exact le_trans low (squares _).1
      · exact le_of_scaled hk1 (by grind)
    · exact e.le (le_of_scaled (show 0 < 1 + k by grind) (by grind))
  · intro a ha x
    have hx : x = e.cast (dot a.q s) := by
      rw [cast_dot, ← move, dot_comm _ (diff c u), dot_diff, dot_comm c, dot_comm u]
    have near := (query a.q).2
    change ((1-k)*(dot a.q b - dot a.q s + factorCovariance U a.q (gradient X y b))) *
      ((1-k)*(dot a.q b - dot a.q s + factorCovariance U a.q (gradient X y b))) ≤ _ at near
    have inside := encloses_sound (x := dot a.q s) hk1 (all a ha)
      (le_trans (le_of_eq (by grind)) near)
    rw [hx]
    exact ⟨e.le inside.1, e.le inside.2⟩

/-- **Centering.** When column `j` is the intercept, a check on responses measured from any origin
`o` certifies the original responses: the residual is unchanged and a query gains `q j * o`. The
origin may be irrational and need not be stored. -/
theorem fitCheck_centered {X : Mat n p Rat} {U : Mat p p Rat} {y : Vec n Rat} {b : Vec p Rat}
    {k : Rat} {S : Interval} {Q : List (Query p)} (ok : fitCheck X U y b k S Q)
    (j : Fin p) (intercept : ∀ i, X i j = 1) (o : R) {c : Vec p R} :
    let A := liftM e.cast X
    let Y := fun i => e.cast (y i) + o
    LeastSquares A Y c →
    (e.cast S.lo ≤ rss A Y c ∧ rss A Y c ≤ e.cast S.hi) ∧
    ∀ a ∈ Q, let x := dot (liftV e.cast a.q) c - e.cast (a.q j) * o
      e.cast a.value.lo ≤ x ∧ x ≤ e.cast a.value.hi := by
  have move (v : Vec p R) : dot v (fun i => unit j i * o) = v j * o := by
    rw [dot_scale, dot_comm, dot_unit]
  have response : (fun i => liftV e.cast y i + mv (liftM e.cast X) (fun i => unit j i * o) i) =
      fun i => e.cast (y i) + o := by
    funext i
    have : mv (liftM e.cast X) (fun i => unit j i * o) i = e.cast (X i j) * o := move _
    rw [this, intercept, e.one, Semiring.one_mul]
    rfl
  have := fitCheck_sound e ok (fun i => unit j i * o) (c := c)
  simp only [response, move] at this
  exact this

/-- The narrowest residual enclosure `fitCheck` accepts. Its width is second order: at most
`2k‖Uᵀg‖²/(1 − k²)`. -/
def residualInterval (X : Mat n p Rat) (U : Mat p p Rat) (y : Vec n Rat) (b : Vec p Rat) (k : Rat) :
    Interval :=
  let (s, w) := reduced X U y b
  let v := dot (fun j : Fin p => w[j]) fun j : Fin p => w[j]
  let lo := s - v * (1-k)⁻¹
  ⟨if lo ≤ 0 then 0 else lo, s - v * (1+k)⁻¹⟩

theorem residualInterval_least {X : Mat n p Rat} {U : Mat p p Rat} {k : Rat}
    (ok : covarianceCheck X U k) (y : Vec n Rat) (b : Vec p Rat) (S : Interval) :
    fitCheck X U y b k S [] ↔
      S.lo ≤ (residualInterval X U y b k).lo ∧ (residualInterval X U y b k).hi ≤ S.hi := by
  obtain ⟨bound, small⟩ := (covarianceCheck_iff X U k).mp ok
  have hk : 0 ≤ k := le_trans (rowNorm_nonneg _) bound
  have scale {a t s v : Rat} (ha : 0 < a) : (v ≤ a*(s - t) ↔ t ≤ s - v * a⁻¹) ∧
      (a*(s - t) ≤ v ↔ s - v * a⁻¹ ≤ t) := by
    have cancel : v * a⁻¹ * a = v := by
      rw [Rat.mul_assoc, Rat.inv_mul_cancel _ (Rat.ne_of_gt ha), Rat.mul_one]
    constructor <;> constructor <;> intro h
    · exact le_of_scaled ha (by grind)
    · have := OrderedRing.mul_nonneg (show 0 ≤ s - v * a⁻¹ - t by grind) (le_of_lt ha)
      grind
    · exact le_of_scaled ha (by grind)
    · have := OrderedRing.mul_nonneg (show 0 ≤ t - (s - v * a⁻¹) by grind) (le_of_lt ha)
      grind
  have view : residualInterval X U y b k =
      let V := factorCovariance U (gradient X y b) (gradient X y b)
      let lo := rss X y b - V * (1-k)⁻¹
      ⟨if lo ≤ 0 then 0 else lo, rss X y b - V * (1+k)⁻¹⟩ := by
    simp [residualInterval, reduced_eq, factorCovariance]
    rfl
  refine (fitCheck_iff X U y b k S []).trans ?_
  rw [view, (scale (show 0 < 1 - k by grind)).1, (scale (show 0 < 1 + k by grind)).2]
  simp only [ok, true_and, List.not_mem_nil, false_implies, implies_true, and_true]
  refine and_congr_left fun _ => ?_
  split <;> grind

end Check

end Spike.Linear
