import RowNorm
import Gram

open Lean.Grind Std
namespace Spike.Linear

variable {n p : Nat} {R : Type} [CommRing R]

/-- `Uᵀ(XᵀX)U − I` for a stored inverse factor `U`. -/
def defect (X : Mat n p R) (U : Mat p p R) : Mat p p R :=
  fun i j => matmul (matmul (tr U) (gram X)) U i j - unit i j

/-- The covariance `u B vᵀ` of two predictions, before scaling by the residual variance. -/
def covariance (B : Mat p p R) (u v : Vec p R) := dot u (mv B v)

/-- The same covariance computed from a stored factor as `(Uᵀu)·(Uᵀv)`. -/
def factorCovariance (U : Mat p p R) (u v : Vec p R) := dot (mv (tr U) u) (mv (tr U) v)

theorem defect_form (X : Mat n p R) (U : Mat p p R) (w z : Vec p R) :
    dot w (mv (defect X U) z) = dot (mv X (mv U w)) (mv X (mv U z)) - dot w z := by
  have action : mv (defect X U) z = diff (mv (tr U) (mv (tr X) (mv X (mv U z)))) z := by
    rw [← gram_action, ← matmul_action, ← matmul_action]
    funext i
    change dot (diff (matmul (matmul (tr U) (gram X)) U i) (unit i)) z = _
    rw [dot_diff, dot_unit]
    rfl
  rw [action, dot_comm, dot_diff, dot_comm z, dot_comm _ w, adjoint, adjoint]
  rfl

theorem defect_symmetric (X : Mat n p R) (U : Mat p p R) (i j : Fin p) :
    defect X U i j = defect X U j i := by
  have entry (i j : Fin p) : defect X U i j = dot (unit i) (mv (defect X U) (unit j)) := by
    rw [dot_unit]
    exact ((dot_comm _ _).trans (dot_unit j _)).symm
  rw [entry, entry j, defect_form, defect_form, dot_comm, dot_comm (unit i)]

theorem covariance_identity {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B)
    (u v : Vec p R) : covariance B u v = dot (mv (matmul X B) u) (mv (matmul X B) v) := by
  rw [matmul_action, matmul_action, adjoint, ← gram_action, inv]
  rfl

private theorem combine {m : Nat} (A : Mat m p R) (u v : Vec p R) (s t : R) :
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

section Generic
variable [DecidableLE R] {X : Mat n p R} {B U : Mat p p R} {k : R}

/-- The factor nearly preserves length: `|‖XUz‖² − ‖z‖²| ≤ k‖z‖²`. -/
theorem defect_energy (h : rowNorm (defect X U) ≤ k) (z : Vec p R) :
    (1-k) * dot z z ≤ dot (mv X (mv U z)) (mv X (mv U z)) ∧
    dot (mv X (mv U z)) (mv X (mv U z)) ≤ (1+k) * dot z z := by
  have bilinear := rowSums_bilinear _ (defect_symmetric X U)
    fun i => le_trans (rowSums_le_rowNorm _ i) h
  let m : Vec p R := diff (fun _ => 0) z
  have neg (y : Vec p R) : dot m y = -dot z y := by
    rw [dot_diff, dot_zero]
    grind
  have up := bilinear z z
  have down := bilinear m z
  rw [neg, neg, dot_comm z m, neg] at down
  rw [defect_form] at up down
  grind

theorem defect_injective (h : rowNorm (defect X U) ≤ k) (small : k < 1) (v : Vec p R)
    (zero : mv U v = fun _ => 0) : v = fun _ => 0 := by
  have low := (defect_energy h v).1
  have hx : mv X (fun _ : Fin p => (0 : R)) = fun _ => 0 := by
    funext i
    exact (dot_comm _ _).trans (dot_zero _)
  rw [zero, hx, dot_zero] at low
  obtain ⟨hv, hz⟩ := squares v
  have := le_of_scaled (a := dot v v) (b := 0) (show 0 < 1 - k by grind) (by grind)
  exact hz (by grind)

/-- A factor that passes leaves the design with independent columns. -/
theorem defect_full_rank (h : rowNorm (defect X U) ≤ k) (small : k < 1) (v : Vec p R)
    (zero : mv X v = fun _ => 0) : v = fun _ => 0 := by
  obtain ⟨s, w, hs, hw⟩ := reaches U (defect_injective h small) v
  have flat : mv X (mv U w) = fun _ => 0 := by
    rw [hw]
    funext i
    have : mv X v i * s = 0 := by rw [zero]; grind
    exact (dot_scale _ _ _).trans this
  have low := (defect_energy h w).1
  rw [flat, dot_zero] at low
  obtain ⟨nonneg, only⟩ := squares w
  have := le_of_scaled (a := dot w w) (b := 0) (show 0 < 1 - k by grind) (by grind)
  have hz := only (by grind)
  funext i
  have hi : v i * s = 0 := by
    rw [← congrFun hw i, hz]
    exact (dot_comm _ _).trans (dot_zero _)
  exact Classical.byContradiction fun ne => mul_ne_zero ne hs hi

/-- **Relative leverage error.** If `‖Uᵀ(XᵀX)U − I‖∞ ≤ k < 1`,
the leverage computed from `U` is within a factor `1 ± k` of the exact leverage, for every row. -/
theorem leverage_error (inv : RightInverse X B) (h : rowNorm (defect X U) ≤ k)
    (small : k < 1) (q : Vec p R) :
    (1-k) * leverage B q ≤ factorCovariance U q q ∧
    factorCovariance U q q ≤ (1+k) * leverage B q := by
  have hk := le_trans (rowNorm_nonneg _) h
  let z := mv (tr U) q
  let V := dot z z
  let H := leverage B q
  have fit : H = dot (mv X (mv B q)) (mv X (mv B q)) := leverage_identity inv q
  have hH : 0 ≤ H := by rw [fit]; exact (squares _).1
  have hV : 0 ≤ V := (squares z).1
  change (1-k) * H ≤ V ∧ V ≤ (1+k) * H
  constructor
  · obtain ⟨s, w, hs, hw⟩ := reaches U (defect_injective h small) (mv B q)
    have energy := (defect_energy h w).1
    have scaled : mv X (mv U w) = fun i => mv X (mv B q) i * s := by
      rw [hw]
      exact funext fun _ => dot_scale _ _ _
    rw [scaled, dot_scale, dot_comm _ (mv X (mv B q)), dot_scale, ← fit] at energy
    have pair : dot z w = H * s := by
      rw [← adjoint, hw, dot_scale]
      rfl
    have cs := cauchy z w
    rw [pair] at cs
    rcases lt_trichotomy 0 H with pos | zero | neg
    · have hss : 0 < s*s := by
        have := square_nonneg s
        have := mul_ne_zero hs hs
        grind
      have a := OrderedRing.mul_nonneg hV (show 0 ≤ H*s*s - (1-k) * dot w w by grind)
      have b := OrderedRing.mul_nonneg (show 0 ≤ 1-k by grind)
        (show 0 ≤ V * dot w w - H*s*(H*s) by grind)
      exact le_of_scaled (OrderedRing.mul_pos pos hss) (by grind)
    · rw [← zero]
      grind
    · grind
  · have energy := (defect_energy h z).2
    have pair : V = dot (mv X (mv B q)) (mv X (mv U z)) := by
      rw [adjoint, ← gram_action, inv, adjoint]
    have cs := cauchy (mv X (mv B q)) (mv X (mv U z))
    rw [← pair, ← fit] at cs
    rcases lt_trichotomy 0 V with pos | zero | neg
    · have := OrderedRing.mul_nonneg hH
        (show 0 ≤ (1+k) * V - dot (mv X (mv U z)) (mv X (mv U z)) by grind)
      exact le_of_scaled pos (by grind)
    · have := OrderedRing.mul_nonneg (show 0 ≤ 1+k by grind) hH
      grind
    · grind

/-- **Covariance error.** The same bound controls every pair of rows:
`|uUUᵀvᵀ − uBvᵀ| ≤ k √(h(u) h(v))`, stated without the square root. -/
theorem covariance_error (inv : RightInverse X B) (h : rowNorm (defect X U) ≤ k)
    (small : k < 1) (u v : Vec p R) :
    let M := factorCovariance U u v - covariance B u v
    M*M ≤ k*k * (leverage B u * leverage B v) := by
  intro M
  have hk := le_trans (rowNorm_nonneg _) h
  have near := leverage_error inv h small
  have identity := covariance_identity inv
  have lev (q : Vec p R) : leverage B q = dot (mv (matmul X B) q) (mv (matmul X B) q) := identity q q
  have polar (s t : R) : 2*s*t*M ≤ k * (s*s * leverage B u + t*t * leverage B v) := by
    have a := (near (diff (fun i => u i * s) fun i => v i * t)).1
    have b := (near (diff (fun i => u i * s) fun i => v i * -t)).2
    rw [lev, factorCovariance, combine, combine, ← lev, ← lev, ← identity] at a b
    simp only [M, factorCovariance]
    grind
  have hv : 0 ≤ leverage B v := by rw [lev]; exact (squares _).1
  rcases lt_trichotomy 0 (leverage B v) with pos | zero | neg
  · rcases lt_trichotomy 0 k with hk | rfl | hk
    · have := polar (k * leverage B v) M
      have := le_of_scaled (a := M*M) (b := k*k * (leverage B u * leverage B v))
        (OrderedRing.mul_pos hk pos) (by grind)
      exact this
    · have := polar 1 M
      grind
    · grind
  · have stored := (near v).2
    rw [← zero] at stored
    have flat := (squares (mv (tr U) v)).2 (by
      have := (squares (mv (tr U) v)).1
      simp only [factorCovariance] at stored
      grind)
    have exact_flat := (squares (mv (matmul X B) v)).2 (by rw [← lev, ← zero])
    have : M = 0 := by
      simp only [M, identity, factorCovariance, flat, exact_flat]
      rw [dot_comm, dot_zero, dot_comm, dot_zero]
      grind
    rw [this, ← zero]
    grind
  · grind

end Generic

omit [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R] in
theorem cast_defect (e : Embedding R) (X : Mat n p Rat) (U : Mat p p Rat) :
    liftM e.cast (defect X U) = defect (liftM e.cast X) (liftM e.cast U) := by
  have product {a b c : Nat} (A : Mat a b Rat) (B : Mat b c Rat) :
      liftM e.cast (matmul A B) = matmul (liftM e.cast A) (liftM e.cast B) := by
    funext i j
    exact cast_dot e _ _
  funext i j
  change e.cast (matmul (matmul (tr U) (gram X)) U i j - unit i j) = _
  rw [e.sub]
  have left := congrFun (congrFun (product (matmul (tr U) (gram X)) U) i) j
  rw [product (tr U) (gram X), cast_gram] at left
  change e.cast (matmul (matmul (tr U) (gram X)) U i j) = _ at left
  have right : e.cast (unit i j) = unit i j := by
    simp only [unit]
    split
    · exact e.one
    · exact e.zero
  rw [left, right]
  rfl

end Ordered

/-- `‖Uᵀ(XᵀX)U − I‖∞` in exact arithmetic, with both products stored once. -/
def covarianceError (X : Mat n p Rat) (U : Mat p p Rat) : Rat :=
  let G := Vector.ofFn fun i => Vector.ofFn (gram X i)
  let H := Vector.ofFn fun i => Vector.ofFn fun (j : Fin p) => dot (tr U i) fun k => G[k][j]
  rowNorm fun i j => dot (fun k => H[i][k]) (tr U j) - unit i j

theorem covarianceError_eq (X : Mat n p Rat) (U : Mat p p Rat) :
    covarianceError X U = rowNorm (defect X U) := by
  simp [covarianceError]
  rfl

def covarianceCheck (X : Mat n p Rat) (U : Mat p p Rat) (k : Rat) : Bool :=
  decide (covarianceError X U ≤ k ∧ k < 1)

theorem covarianceCheck_iff (X : Mat n p Rat) (U : Mat p p Rat) (k : Rat) :
    covarianceCheck X U k ↔ rowNorm (defect X U) ≤ k ∧ k < 1 := by
  simp [covarianceCheck, covarianceError_eq]

/-- Acceptance alone supplies the inverse that `covarianceCheck_sound` takes, so its conclusion is
never empty and the design needs no separate rank check. -/
theorem covarianceCheck_inverse [LE R] [LT R] (e : Embedding R) (X : Mat n p Rat) (U : Mat p p Rat)
    (k : Rat) (ok : covarianceCheck X U k) :
    ∃ B : Mat p p Rat, RightInverse (liftM e.cast X) (liftM e.cast B) := by
  obtain ⟨bound, small⟩ := (covarianceCheck_iff X U k).mp ok
  have inj (v : Vec p Rat) (hv : mv (gram X) v = fun _ => 0) : v = fun _ => 0 := by
    refine defect_full_rank bound small v ((squares (mv X v)).2 ?_)
    rw [adjoint, ← gram_action, hv, dot_zero]
  have column (j : Fin p) : ∃ b : Vec p Rat, ∀ i, dot (gram X i) b = unit i j := by
    obtain ⟨s, v, hs, hv⟩ := reaches (gram X) inj fun i => unit i j
    refine ⟨fun i => v i * s⁻¹, fun i => ?_⟩
    have hi : dot (gram X i) v = unit i j * s := congrFun hv i
    rw [dot_scale, hi, Rat.mul_assoc, Rat.mul_inv_cancel _ hs, Rat.mul_one]
  let B : Mat p p Rat := fun i j => Classical.choose (column j) i
  refine ⟨B, fun z => funext fun i => ?_⟩
  change dot (gram (liftM e.cast X) i) (mv (liftM e.cast B) z) = z i
  rw [adjoint, ← dot_unit i z]
  congr 1
  funext j
  rw [← cast_gram e X]
  change dot (liftV e.cast (tr B j)) (liftV e.cast (gram X i)) = _
  rw [← cast_dot, dot_comm, show dot (gram X i) (tr B j) = unit i j from
    Classical.choose_spec (column j) i]
  simp only [unit]
  split
  · exact e.one
  · exact e.zero

/-- An accepted factor bounds the variance and covariance of every prediction in any ordered
extension of the rationals, including rows with irrational coordinates. -/
theorem covarianceCheck_sound [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]
    (e : Embedding R) (X : Mat n p Rat) (U : Mat p p Rat) (k : Rat) (ok : covarianceCheck X U k)
    {B : Mat p p R} (inv : RightInverse (liftM e.cast X) B) :
    (∀ q, (1 - e.cast k) * leverage B q ≤ factorCovariance (liftM e.cast U) q q ∧
      factorCovariance (liftM e.cast U) q q ≤ (1 + e.cast k) * leverage B q) ∧
    ∀ u v, let M := factorCovariance (liftM e.cast U) u v - covariance B u v
      M*M ≤ e.cast k * e.cast k * (leverage B u * leverage B v) := by
  classical
  obtain ⟨bound, small⟩ := (covarianceCheck_iff X U k).mp ok
  have norm : rowNorm (defect (liftM e.cast X) (liftM e.cast U)) ≤ e.cast k := by
    have order (a b : Rat) : e.cast a ≤ e.cast b ↔ a ≤ b :=
      ⟨fun h => not_lt.mp fun k => not_le.mpr (e.lt k) h, e.le⟩
    have neg (a : Rat) : e.cast (-a) = -e.cast a := by
      rw [show -a = 0 - a by grind, e.sub, e.zero]
      grind
    have := rowNorm_map e.cast e.zero e.add neg order (defect X U)
    rw [← cast_defect]
    exact le_trans (le_of_eq this) (e.le bound)
  have lt := e.lt small
  rw [e.one] at lt
  exact ⟨leverage_error inv norm lt, covariance_error inv norm lt⟩

/-- The integer matrix the shipped check forms after clearing denominators: `Fᵀ(DᵀD)F − cI`. -/
def integerDefect (D : Mat n p Int) (F : Mat p p Int) (c : Int) : Mat p p Int :=
  fun i j => matmul (matmul (tr F) (gram D)) F i j - c * unit i j

/-- Clearing the denominators `a` of the design and `b` of the factor leaves the error unchanged:
it is the integer row sum norm divided by `(ab)²`. -/
theorem covarianceError_integer (D : Mat n p Int) (F : Mat p p Int) (a b : Int)
    (ha : a ≠ 0) (hb : b ≠ 0) :
    let c := (a*b)*(a*b)
    covarianceError (fun i j => (D i j : Rat) * (a : Rat)⁻¹) (fun i j => (F i j : Rat) * (b : Rat)⁻¹) =
      ((rowNorm (integerDefect D F c) : Int) : Rat) * (c : Rat)⁻¹ := by
  intro c
  have cast_product {l m r : Nat} (A : Mat l m Int) (B : Mat m r Int) (s t : Rat) :
      matmul (fun i j => (A i j : Rat) * s) (fun i j => (B i j : Rat) * t) =
        fun i j => ((matmul A B i j : Int) : Rat) * (s*t) := by
    have cast {k : Nat} (x y : Vec k Int) :
        ((dot x y : Int) : Rat) = dot (fun i => (x i : Rat)) fun i => (y i : Rat) := by
      induction k with
      | zero => rfl
      | succ k ih =>
        have := ih (fun i => x i.succ) fun i => y i.succ
        simp only [dot, total, Rat.intCast_add, Rat.intCast_mul] at *
        rw [this]
    funext i j
    change dot (fun k => (A i k : Rat) * s) (fun k => (B k j : Rat) * t) = _
    rw [dot_scale, dot_comm, dot_scale, dot_comm, ← cast]
    exact Rat.mul_assoc _ _ _
  have hc : 0 < c := by
    have le : 0 ≤ c := square_nonneg (a*b)
    have ne : c ≠ 0 := mul_ne_zero (mul_ne_zero ha hb) (mul_ne_zero ha hb)
    omega
  have ha' : (a : Rat) ≠ 0 := by simpa using ha
  have hb' : (b : Rat) ≠ 0 := by simpa using hb
  have hc' : (0 : Rat) < c := Rat.intCast_pos.mpr hc
  have inverse : (c : Rat)⁻¹ = (b : Rat)⁻¹ * ((a : Rat)⁻¹ * (a : Rat)⁻¹) * (b : Rat)⁻¹ := by
    simp only [c, Rat.intCast_mul]
    grind
  have entries : defect (fun i j => (D i j : Rat) * (a : Rat)⁻¹) (fun i j => (F i j : Rat) * (b : Rat)⁻¹) =
      fun i j => ((integerDefect D F c i j : Int) : Rat) * (c : Rat)⁻¹ := by
    have g := cast_product (tr D) D (a : Rat)⁻¹ (a : Rat)⁻¹
    have l := cast_product (tr F) (gram D) (b : Rat)⁻¹ ((a : Rat)⁻¹ * (a : Rat)⁻¹)
    have r := cast_product (matmul (tr F) (gram D)) F ((b : Rat)⁻¹ * ((a : Rat)⁻¹ * (a : Rat)⁻¹)) (b : Rat)⁻¹
    funext i j
    change matmul (matmul (fun i j => ((tr F i j : Int) : Rat) * (b : Rat)⁻¹)
      (matmul (fun i j => ((tr D i j : Int) : Rat) * (a : Rat)⁻¹) fun i j => (D i j : Rat) * (a : Rat)⁻¹)) _ i j - _ = _
    rw [g]
    change matmul (matmul _ fun i j => ((gram D i j : Int) : Rat) * _) _ i j - _ = _
    rw [l, r, ← inverse]
    have one : ((unit i j : Int) : Rat) = unit i j := by
      simp only [unit]
      split <;> rfl
    have cancel := Rat.mul_inv_cancel (c : Rat) (Rat.ne_of_gt hc')
    simp only [integerDefect, Rat.intCast_sub, Rat.intCast_mul c, one]
    grind
  have hi : (0 : Rat) < (c : Rat)⁻¹ := Rat.inv_pos.mpr hc'
  rw [covarianceError_eq, entries]
  refine rowNorm_map (fun x : Int => (x : Rat) * (c : Rat)⁻¹) (by simp) (fun x y => ?_) (fun x => ?_)
    (fun x y => ?_) _
  · rw [Rat.intCast_add]
    grind
  · rw [Rat.intCast_neg]
    grind
  · refine ⟨fun h => Rat.intCast_le_intCast.mp (le_of_scaled hi h), fun h => ?_⟩
    have le : (x : Rat) ≤ y := Rat.intCast_le_intCast.mpr h
    have := OrderedRing.mul_nonneg (show 0 ≤ (y : Rat) - x by grind) (le_of_lt hi)
    grind

/-- The factors `1 ± k` cannot be tightened: with one coefficient, a factor `t` in place of `1`
has error `t² − 1` and scales the leverage by exactly `1 + (t² − 1)`. -/
theorem leverage_error_attained (t : R) (q : Vec 1 R) :
    let X : Mat 1 1 R := unit
    let U : Mat 1 1 R := fun _ _ => t
    RightInverse X unit ∧ defect X U 0 0 = t*t - 1 ∧
      factorCovariance U q q = (1 + (t*t - 1)) * leverage unit q := by
  refine ⟨fun z => funext fun i => ?_, ?_, ?_⟩
  · obtain rfl : i = 0 := Fin.fin_one_eq_zero i
    simp only [mv, gram, tr, dot, total, unit]
    grind
  · simp only [defect, matmul, gram, tr, dot, total, unit]
    grind
  · simp only [factorCovariance, leverage, mv, tr, dot, total, unit]
    grind

end Spike.Linear
