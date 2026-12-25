import FitBounds
import Checker

open Lean.Grind Std
namespace Spike.Linear

/-- What the check concludes about one prediction and one limit. `uncertain` claims nothing. `invalid`
means that the fit, the quantile bracket or the residual degrees of freedom were refused. -/
inductive Clearance where | clears | fails | uncertain | invalid
  deriving DecidableEq, Repr

/-- `t √(r/f) √(1+h) < m` without a root or a division: `m` is the margin to the limit, `r` the
residual sum of squares, `f` its degrees of freedom and `h` the leverage. -/
def Clears {R : Type} [CommRing R] [LE R] [LT R] (m t r f h : R) : Prop :=
  0 < m ∧ t*t*r*(1+h) < m*m*f

/-- The least and greatest margin of a value in `v`. -/
def margins (side : Side) (limit : Rat) (v : Interval) : Interval :=
  match side with
  | .upper => ⟨limit - v.hi, limit - v.lo⟩
  | .lower => ⟨v.lo - limit, v.hi - limit⟩

/-- Compare squares at both ends of every enclosure. `V` is the stored leverage, whose exact value
lies between `V/(1+k)` and `V/(1-k)`. -/
def decideClearance (M S T : Interval) (k V f : Rat) : Clearance :=
  if 0 < M.lo ∧ T.hi*T.hi*S.hi*((1-k) + V) < M.lo*M.lo*f*(1-k) then .clears
  else if M.hi ≤ 0 ∨ (0 ≤ S.lo ∧ M.hi*M.hi*f*(1+k) ≤ T.lo*T.lo*S.lo*((1+k) + V)) then .fails
  else .uncertain

variable {n p : Nat}

/-- Decide `q·b* + t s √(1+h) < limit`, or `limit < q·b* − t s √(1+h)` for a lower limit, for the
exact fit `b*` and every `t` in the bracket `T`, from stored coefficients `b` and a stored factor. -/
def clearance (X : Mat n p Rat) (U : Mat p p Rat) (y : Vec n Rat) (b : Vec p Rat) (k : Rat)
    (S : Interval) (a : Query p) (side : Side) (limit : Rat) (T : Interval) : Clearance :=
  if fitCheck X U y b k S [a] ∧ 0 < T.lo ∧ T.lo ≤ T.hi ∧ p < n then
    let z := Vector.ofFn (mv (tr U) a.q)
    decideClearance (margins side limit a.value) S T k
      (dot (fun j : Fin p => z[j]) fun j : Fin p => z[j]) ((n - p : Nat) : Rat)
  else .invalid

theorem clearance_eq (X : Mat n p Rat) (U : Mat p p Rat) (y : Vec n Rat) (b : Vec p Rat) (k : Rat)
    (S : Interval) (a : Query p) (side : Side) (limit : Rat) (T : Interval) :
    clearance X U y b k S a side limit T =
      if fitCheck X U y b k S [a] ∧ 0 < T.lo ∧ T.lo ≤ T.hi ∧ p < n then
        decideClearance (margins side limit a.value) S T k (factorCovariance U a.q a.q)
          ((n - p : Nat) : Rat)
      else .invalid := by
  simp [clearance, factorCovariance]

/-- What a verdict promises about a proposition that depends on the quantile. -/
def Clearance.Means {R : Type} (P : R → Prop) (inside : R → Prop) : Clearance → Prop
  | .clears => ∀ t, inside t → P t
  | .fails => ∀ t, inside t → ¬P t
  | .uncertain | .invalid => True

section Ordered
variable {R : Type} [CommRing R] [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

private theorem mono {a b c d : R} (ha : 0 ≤ a) (hab : a ≤ b) (hc : 0 ≤ c) (hcd : c ≤ d) :
    a*c ≤ b*d := by
  have := OrderedRing.mul_nonneg (show 0 ≤ b - a by grind) hc
  have := OrderedRing.mul_nonneg (le_trans ha hab) (show 0 ≤ d - c by grind)
  grind

private theorem lt_of_scaled {a b c : R} (hc : 0 < c) (h : a*c < b*c) : a < b := by
  refine not_le.mp fun le => ?_
  have := OrderedRing.mul_nonneg (show 0 ≤ a - b by grind) (le_of_lt hc)
  grind

/-- With a residual deviation `s` and a prediction factor `root`, the squared test is the usual
one-sided comparison. -/
theorem clears_iff {m t r f h s root : R} (hf : 0 < f) (ht : 0 ≤ t) (hs : 0 ≤ s) (hr : 0 ≤ root)
    (var : s*s*f = r) (square : root*root = 1+h) : Clears m t r f h ↔ t*s*root < m := by
  rw [← sqrt_free m t s h root ht hs hr square, Clears, Strict, ← var]
  refine and_congr_right fun _ => ⟨fun lt => lt_of_scaled hf (by grind), fun lt => ?_⟩
  have := OrderedRing.mul_pos (show 0 < m*m - t*t*(s*s)*(1+h) by grind) hf
  grind

/-- A prediction whose bound equals the limit does not clear it. -/
theorem not_clears_boundary {m t r f h : R} (eq : t*t*r*(1+h) = m*m*f) : ¬Clears m t r f h := by
  intro ⟨_, lt⟩
  grind

omit [LawfulOrderLT R] in
/-- With zero residual variance only the sign of the margin matters, so touching the limit fails. -/
theorem clears_zero {m t f h : R} (hf : 0 < f) : Clears m t 0 f h ↔ 0 < m := by
  refine ⟨And.left, fun hm => ⟨hm, ?_⟩⟩
  have := OrderedRing.mul_pos (OrderedRing.mul_pos hm hm) hf
  grind

private theorem clears_of {m t r f h N Th Sh K V : R} (hN : 0 < N) (hm : N ≤ m) (ht : 0 ≤ t)
    (hT : t ≤ Th) (hr : 0 ≤ r) (hS : r ≤ Sh) (hh : 0 ≤ h) (hK : 0 < 1-K) (hV : (1-K)*h ≤ V)
    (hf : 0 < f) (test : Th*Th*Sh*((1-K)+V) < N*N*f*(1-K)) : Clears m t r f h := by
  have hl := OrderedRing.mul_nonneg (le_of_lt hK) (show 0 ≤ 1+h by grind)
  have one := mono (OrderedRing.mul_nonneg (square_nonneg t) hr) (mono (square_nonneg t)
    (mono ht hT ht hT) hr hS) hl (show (1-K)*(1+h) ≤ (1-K)+V by grind)
  have two := mono (square_nonneg N) (mono (le_of_lt hN) hm (le_of_lt hN) hm)
    (le_of_lt (OrderedRing.mul_pos hf hK)) (le_refl _)
  exact ⟨lt_of_lt_of_le hN hm, lt_of_scaled hK (by grind)⟩

private theorem not_clears_of {m t r f h F Tl Sl K V : R} (hm : m ≤ F) (hTl : 0 ≤ Tl)
    (hT : Tl ≤ t) (hSl : 0 ≤ Sl) (hS : Sl ≤ r) (hK : 0 < 1+K) (hV0 : 0 ≤ V) (hV : V ≤ (1+K)*h)
    (hf : 0 < f) (test : F*F*f*(1+K) ≤ Tl*Tl*Sl*((1+K)+V)) : ¬Clears m t r f h := by
  intro ⟨pos, lt⟩
  have one := mono (OrderedRing.mul_nonneg (square_nonneg Tl) hSl) (mono (square_nonneg Tl)
    (mono hTl hT hTl hT) hSl hS) (show 0 ≤ (1+K)+V by grind)
    (show (1+K)+V ≤ (1+K)*(1+h) by grind)
  have two := mono (square_nonneg m) (mono (le_of_lt pos) hm (le_of_lt pos) hm)
    (le_of_lt (OrderedRing.mul_pos hf hK)) (le_refl _)
  have := OrderedRing.mul_pos (show 0 < m*m*f - t*t*r*(1+h) by grind) hK
  grind

variable (e : Embedding R)

private theorem cast_margins {side : Side} {limit : Rat} {v : Interval} {x : R}
    (lo : e.cast v.lo ≤ x) (hi : x ≤ e.cast v.hi) :
    e.cast (margins side limit v).lo ≤ margin side (e.cast limit) x ∧
      margin side (e.cast limit) x ≤ e.cast (margins side limit v).hi := by
  cases side <;> simp only [margins, margin, e.sub] <;> grind

private theorem decide_sound {M S T : Interval} {k V f : Rat} {m r h : R}
    (hM : e.cast M.lo ≤ m ∧ m ≤ e.cast M.hi) (hS : e.cast S.lo ≤ r ∧ r ≤ e.cast S.hi)
    (hr : 0 ≤ r) (hh : 0 ≤ h) (hT : 0 < T.lo) (hk : 0 ≤ k) (hk1 : k < 1) (hV : 0 ≤ V)
    (lev : (1 - e.cast k)*h ≤ e.cast V ∧ e.cast V ≤ (1 + e.cast k)*h) (hf : 0 < f) :
    (decideClearance M S T k V f).Means (fun t => Clears m t r (e.cast f) h)
      fun t => e.cast T.lo ≤ t ∧ t ≤ e.cast T.hi := by
  have hT' := e.lt hT
  have hk' := e.le hk
  have hk1' := e.lt hk1
  have hV' := e.le hV
  have hf' := e.lt hf
  rw [e.zero] at hT' hk' hV' hf'
  rw [e.one] at hk1'
  unfold decideClearance
  split
  · rename_i test
    intro t ht
    have pos := e.lt test.1
    have lt := e.lt test.2
    simp only [e.mul, e.add, e.sub, e.one, e.zero] at pos lt
    exact clears_of pos hM.1 (by grind) ht.2 hr hS.2 hh (by grind) lev.1 hf' lt
  · split
    · rename_i test
      intro t ht
      rcases test with neg | ⟨low, le⟩
      · have := e.le neg
        rw [e.zero] at this
        intro ⟨pos, _⟩
        grind
      · have low := e.le low
        have le := e.le le
        simp only [e.mul, e.add, e.one, e.zero] at low le
        exact not_clears_of hM.2 (le_of_lt hT') ht.1 low hS.1 (by grind) hV' lev.2 hf' le
    · trivial

variable {X : Mat n p Rat} {U : Mat p p Rat} {y : Vec n Rat} {b : Vec p Rat} {k : Rat}
  {S T : Interval} {a : Query p} {side : Side} {limit : Rat}

/-- **Soundness.** In every ordered extension of the rationals, and for every exact fit `c`, inverse
`B` and quantile `t` in the bracket, `clears` proves the strict one-sided bound and `fails` refutes
it. The stored coefficients need not be exact. The response may be moved by any combination `u` of
the columns, which moves the limit by `q·u`. -/
theorem clearance_sound (u : Vec p R) {c : Vec p R} {B : Mat p p R}
    (inv : RightInverse (liftM e.cast X) B) :
    let A := liftM e.cast X
    let Y := fun i => liftV e.cast y i + mv A u i
    let q := liftV e.cast a.q
    LeastSquares A Y c →
    (clearance X U y b k S a side limit T).Means
      (fun t => Clears (margin side (e.cast limit) (dot q c - dot q u)) t (rss A Y c)
        (e.cast ((n - p : Nat) : Rat)) (leverage B q))
      fun t => e.cast T.lo ≤ t ∧ t ≤ e.cast T.hi := by
  intro A Y q best
  rw [clearance_eq]
  split
  · rename_i ok
    obtain ⟨fit, hT, -, df⟩ := ok
    have cov := ((fitCheck_iff X U y b k S [a]).mp fit).1
    obtain ⟨bound, small⟩ := (covarianceCheck_iff X U k).mp cov
    obtain ⟨residual, query⟩ := fitCheck_sound e fit u best
    have lev := (covarianceCheck_sound e X U k cov inv).1 q
    have stored : factorCovariance (liftM e.cast U) q q = e.cast (factorCovariance U a.q a.q) := by
      rw [factorCovariance, factorCovariance, cast_dot, cast_mv]
      rfl
    rw [stored] at lev
    refine decide_sound e (cast_margins e (query a (by simp)).1 (query a (by simp)).2) residual
      (squares _).1 ?_ hT (le_trans (rowNorm_nonneg _) bound) small (squares _).1 lev
      (Rat.natCast_pos.mpr (Nat.sub_pos_of_lt df))
    rw [leverage_identity inv]
    exact (squares _).1
  · trivial

/-- **The published comparison.** `s` is the exact residual deviation and `root` the exact prediction
factor. `clears` gives `t s √(1+h) < margin` and `fails` gives the opposite, for either side. -/
theorem clearance_prediction (u : Vec p R) {c : Vec p R} {B : Mat p p R}
    (inv : RightInverse (liftM e.cast X) B) {t s root : R}
    (ht : e.cast T.lo ≤ t ∧ t ≤ e.cast T.hi) (hs : 0 ≤ s) (hr : 0 ≤ root)
    (square : root*root = 1 + leverage B (liftV e.cast a.q)) :
    let A := liftM e.cast X
    let Y := fun i => liftV e.cast y i + mv A u i
    let q := liftV e.cast a.q
    let m := margin side (e.cast limit + dot q u) (dot q c)
    LeastSquares A Y c → s*s*e.cast ((n - p : Nat) : Rat) = rss A Y c →
    (clearance X U y b k S a side limit T = .clears → t*s*root < m) ∧
    (clearance X U y b k S a side limit T = .fails → m ≤ t*s*root) := by
  intro A Y q m best var
  have sound := clearance_sound (U := U) (b := b) (k := k) (S := S) (T := T) (a := a) (side := side)
    (limit := limit) e u inv best
  have same : margin side (e.cast limit) (dot q c - dot q u) = m := by
    cases side <;> simp only [m, margin] <;> grind
  have usual (ok : clearance X U y b k S a side limit T ≠ .invalid) :
      Clears m t (rss A Y c) (e.cast ((n - p : Nat) : Rat)) (leverage B q) ↔ t*s*root < m := by
    rw [clearance_eq] at ok
    split at ok
    · rename_i h
      have pos := e.lt h.2.1
      have df := e.lt (Rat.natCast_pos.mpr (Nat.sub_pos_of_lt h.2.2.2))
      rw [e.zero] at pos df
      exact clears_iff df (le_trans (le_of_lt pos) ht.1) hs hr var square
    · exact absurd rfl ok
  constructor <;> intro verdict <;> rw [verdict] at sound usual
  · exact (usual (by simp)).mp (same ▸ sound t ht)
  · exact not_lt.mp fun lt => sound t ht (same ▸ (usual (by simp)).mpr lt)

/-- The response exactly as stored, for both sides: the whole one-sided interval lies strictly inside
the limit. -/
theorem clearance_stored {c : Vec p R} {B : Mat p p R}
    (inv : RightInverse (liftM e.cast X) B) {t s root : R}
    (ht : e.cast T.lo ≤ t ∧ t ≤ e.cast T.hi) (hs : 0 ≤ s) (hr : 0 ≤ root)
    (square : root*root = 1 + leverage B (liftV e.cast a.q))
    (best : LeastSquares (liftM e.cast X) (liftV e.cast y) c)
    (var : s*s*e.cast ((n - p : Nat) : Rat) = rss (liftM e.cast X) (liftV e.cast y) c) :
    let x := dot (liftV e.cast a.q) c
    (clearance X U y b k S a .upper limit T = .clears → x + t*s*root < e.cast limit) ∧
    (clearance X U y b k S a .lower limit T = .clears → e.cast limit < x - t*s*root) := by
  intro x
  have flat {m : Nat} (v : Vec m R) : dot v (fun _ => 0) = 0 := (dot_comm _ _).trans (dot_zero _)
  have still : (fun i => liftV e.cast y i + mv (liftM e.cast X) (fun _ => 0) i) = liftV e.cast y := by
    funext i
    rw [mv, flat]
    grind
  have both (side : Side) := (clearance_prediction (y := y) (U := U) (b := b) (k := k) (S := S)
    (side := side) (limit := limit) (c := c) e (fun _ => 0) inv ht hs hr square
    (by rwa [still]) (by rwa [still])).1
  simp only [flat] at both
  refine ⟨fun ok => ?_, fun ok => ?_⟩
  · have := both .upper ok
    simp only [margin] at this
    grind
  · have := both .lower ok
    simp only [margin] at this
    grind

/-- **Centering.** When column `j` is the intercept, a verdict on responses measured from any origin
`o` holds for the original responses and the limit moved by `q j * o`. -/
theorem clearance_centered (j : Fin p) (intercept : ∀ i, X i j = 1) (o : R) {c : Vec p R}
    {B : Mat p p R} (inv : RightInverse (liftM e.cast X) B) {t s root : R}
    (ht : e.cast T.lo ≤ t ∧ t ≤ e.cast T.hi) (hs : 0 ≤ s) (hr : 0 ≤ root)
    (square : root*root = 1 + leverage B (liftV e.cast a.q)) :
    let A := liftM e.cast X
    let Y := fun i => e.cast (y i) + o
    let m := margin side (e.cast limit + e.cast (a.q j) * o) (dot (liftV e.cast a.q) c)
    LeastSquares A Y c → s*s*e.cast ((n - p : Nat) : Rat) = rss A Y c →
    (clearance X U y b k S a side limit T = .clears → t*s*root < m) ∧
    (clearance X U y b k S a side limit T = .fails → m ≤ t*s*root) := by
  have move (v : Vec p R) : dot v (fun i => unit j i * o) = v j * o := by
    rw [dot_scale, dot_comm, dot_unit]
  have response : (fun i => liftV e.cast y i + mv (liftM e.cast X) (fun i => unit j i * o) i) =
      fun i => e.cast (y i) + o := by
    funext i
    have : mv (liftM e.cast X) (fun i => unit j i * o) i = e.cast (X i j) * o := move _
    rw [this, intercept, e.one, Semiring.one_mul]
    rfl
  have := clearance_prediction (y := y) (U := U) (b := b) (k := k) (S := S) (side := side)
    (limit := limit) (c := c) e (fun i => unit j i * o) inv ht hs hr square
  simp only [response, move] at this
  exact this

end Ordered

/-- **Completeness for exact evidence.** When the factor and every enclosure are exact the check
always decides, so `uncertain` is caused only by width in the evidence. -/
theorem decideClearance_exact {m r t V f : Rat} (hV : 0 ≤ V) (hf : 0 < f) :
    decideClearance ⟨m, m⟩ ⟨r, r⟩ ⟨t, t⟩ 0 V f ≠ .uncertain := by
  unfold decideClearance
  split
  · simp
  · split
    · simp
    · rename_i up down
      simp only [_root_.not_and, _root_.not_or, Std.not_lt, Std.not_le] at up down
      have test := up down.1
      have hr : 0 ≤ r := by
        refine not_lt.mp fun neg => ?_
        have := OrderedRing.mul_nonneg (OrderedRing.mul_nonneg (square_nonneg t)
          (show 0 ≤ -r by grind)) (show 0 ≤ 1+V by grind)
        have := OrderedRing.mul_pos (OrderedRing.mul_pos down.1 down.1) hf
        grind
      have := down.2 hr
      grind

end Spike.Linear
