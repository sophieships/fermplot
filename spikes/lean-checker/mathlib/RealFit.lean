import StudentCdf
import Verdict

/-!
# Full quadratic least squares over `ℝ`, stated without the checker

`Data` is a list of settings and responses. The definitions are the textbook ones: `predict_least`
proves the fit minimizes the squared residuals, `recode_fit` proves that an affine change of each
factor leaves the prediction and the leverage unchanged, and `checked_fit` identifies them with the
quantities the checker computes.
-/

open Matrix

namespace Spike.Linear.Live

abbrev Data := List (Point ℝ × ℝ)

/-- Intercept, main effects, interactions, squares. -/
def row (z : Point ℝ) : Fin 10 → ℝ :=
  ![1, z.a, z.b, z.c, z.a * z.b, z.a * z.c, z.b * z.c, z.a ^ 2, z.b ^ 2, z.c ^ 2]

/-- `XᵀX`, as the sum of `row * rowᵀ`. -/
def normal (l : Data) : Matrix (Fin 10) (Fin 10) ℝ :=
  (l.map fun r => vecMulVec (row r.1) (row r.1)).sum

/-- `Xᵀy`. -/
def moment (l : Data) : Fin 10 → ℝ := (l.map fun r => r.2 • row r.1).sum

noncomputable def predict (l : Data) (z : Point ℝ) : ℝ := row z ⬝ᵥ (normal l)⁻¹ *ᵥ moment l

noncomputable def lev (l : Data) (z : Point ℝ) : ℝ := row z ⬝ᵥ (normal l)⁻¹ *ᵥ row z

/-- The residual standard deviation on `n - 10` degrees of freedom. -/
noncomputable def deviation (l : Data) : ℝ :=
  √((l.map fun r => (r.2 - predict l r.1) ^ 2).sum / ((l.length - 10 : ℕ) : ℝ))

/-- `q * s * √(1 + h)`, the distance from the prediction to a limit for one new observation. -/
noncomputable def halfWidth (l : Data) (q : ℝ) (z : Point ℝ) : ℝ :=
  q * deviation l * √(1 + lev l z)

def Clears (side : Side) (limit : ℝ) (l : Data) (q : ℝ) (z : Point ℝ) : Prop :=
  match side with
  | .upper => predict l z + halfWidth l q z < limit
  | .lower => limit < predict l z - halfWidth l q z

theorem normal_perm {l k : Data} (h : l.Perm k) : normal l = normal k := (h.map _).sum_eq

theorem Clears.perm {side : Side} {limit q : ℝ} {l k : Data} {z : Point ℝ} (h : l.Perm k)
    (c : Clears side limit l q z) : Clears side limit k q z := by
  have hm : moment l = moment k := (h.map _).sum_eq
  have hp : predict l = predict k := by funext z; rw [predict, predict, normal_perm h, hm]
  have hv : lev l = lev k := by funext z; rw [lev, lev, normal_perm h]
  have hs : deviation l = deviation k := by
    rw [deviation, deviation, hp, h.length_eq,
      (h.map fun r => (r.2 - predict k r.1) ^ 2).sum_eq]
  have hw : halfWidth l q z = halfWidth k q z := by rw [halfWidth, halfWidth, hs, hv]
  unfold Clears at c ⊢
  rwa [← hp, ← hw]

private theorem expand (l : Data) (b d : Fin 10 → ℝ) :
    (l.map fun r => (r.2 - row r.1 ⬝ᵥ (b + d)) ^ 2).sum =
      (l.map fun r => (r.2 - row r.1 ⬝ᵥ b) ^ 2).sum - 2 * (d ⬝ᵥ (moment l - normal l *ᵥ b)) +
        (l.map fun r => (row r.1 ⬝ᵥ d) ^ 2).sum := by
  induction l with
  | nil => simp [moment, normal]
  | cons r l ih =>
    simp only [moment, normal, List.map_cons, List.sum_cons] at ih ⊢
    rw [ih, add_mulVec, vecMulVec_mulVec, dotProduct_add]
    simp only [dotProduct_sub, dotProduct_add, dotProduct_smul, smul_eq_mul, op_smul_eq_mul,
      dotProduct_comm d (row r.1)]
    ring

/-- `predict` minimizes the sum of squared residuals over all full quadratics. -/
theorem predict_least (l : Data) (rank : IsUnit (normal l).det) (c : Fin 10 → ℝ) :
    (l.map fun r => (r.2 - predict l r.1) ^ 2).sum ≤
      (l.map fun r => (r.2 - row r.1 ⬝ᵥ c) ^ 2).sum := by
  have h := expand l ((normal l)⁻¹ *ᵥ moment l) (c - (normal l)⁻¹ *ᵥ moment l)
  rw [mulVec_mulVec, mul_nonsing_inv _ rank, one_mulVec, sub_self, dotProduct_zero, mul_zero,
    sub_zero, add_sub_cancel] at h
  rw [h]
  refine le_add_of_nonneg_right (List.sum_nonneg fun x hx => ?_)
  obtain ⟨r, -, rfl⟩ := List.mem_map.1 hx
  exact sq_nonneg _
/-! ### Changing the units of the factors -/

noncomputable def encodeReal (c : Box) (z : Point ℝ) : Point ℝ :=
  ⟨(z.a - c.a.lo) / c.a.hi, (z.b - c.b.lo) / c.b.hi, (z.c - c.c.lo) / c.c.hi⟩

noncomputable def recode (c : Box) (l : Data) : Data := l.map fun r => (encodeReal c r.1, r.2)

private def change (i j k p q r : ℝ) : Matrix (Fin 10) (Fin 10) ℝ :=
  !![1, 0, 0, 0, 0, 0, 0, 0, 0, 0;
     i, p, 0, 0, 0, 0, 0, 0, 0, 0;
     j, 0, q, 0, 0, 0, 0, 0, 0, 0;
     k, 0, 0, r, 0, 0, 0, 0, 0, 0;
     i*j, p*j, i*q, 0, p*q, 0, 0, 0, 0, 0;
     i*k, p*k, 0, i*r, 0, p*r, 0, 0, 0, 0;
     j*k, 0, q*k, j*r, 0, 0, q*r, 0, 0, 0;
     i*i, 2*i*p, 0, 0, 0, 0, 0, p*p, 0, 0;
     j*j, 0, 2*j*q, 0, 0, 0, 0, 0, q*q, 0;
     k*k, 0, 0, 2*k*r, 0, 0, 0, 0, 0, r*r]

private theorem row_encode (c : Box) : ∃ T : Matrix (Fin 10) (Fin 10) ℝ,
    ∀ z, row (encodeReal c z) = T *ᵥ row z := by
  refine ⟨change (-c.a.lo / c.a.hi) (-c.b.lo / c.b.hi) (-c.c.lo / c.c.hi)
    (1 / c.a.hi) (1 / c.b.hi) (1 / c.c.hi), fun z => ?_⟩
  ext i
  fin_cases i <;>
    simp [row, encodeReal, change, mulVec, dotProduct, Fin.sum_univ_succ] <;> ring

private theorem normal_recode {c : Box} {T : Matrix (Fin 10) (Fin 10) ℝ}
    (hT : ∀ z, row (encodeReal c z) = T *ᵥ row z) (l : Data) :
    normal (recode c l) = T * normal l * Tᵀ := by
  induction l with
  | nil => simp [normal, recode]
  | cons r l ih =>
    simp only [normal, recode, List.map_cons, List.sum_cons] at ih ⊢
    rw [ih, hT, mul_add, add_mul, mul_vecMulVec, vecMulVec_mul, vecMul_transpose]

private theorem moment_recode {c : Box} {T : Matrix (Fin 10) (Fin 10) ℝ}
    (hT : ∀ z, row (encodeReal c z) = T *ᵥ row z) (l : Data) :
    moment (recode c l) = T *ᵥ moment l := by
  induction l with
  | nil => simp [moment, recode]
  | cons r l ih =>
    simp only [moment, recode, List.map_cons, List.sum_cons] at ih ⊢
    rw [ih, hT, mulVec_add, mulVec_smul]

/-- Fitting in coded factors gives the same rank, predictions and leverages as fitting in the
original ones. -/
theorem recode_fit (c : Box) (l : Data) (rank : IsUnit (normal (recode c l)).det) :
    IsUnit (normal l).det ∧ (∀ z, predict (recode c l) (encodeReal c z) = predict l z) ∧
      ∀ z, lev (recode c l) (encodeReal c z) = lev l z := by
  obtain ⟨T, hT⟩ := row_encode c
  have hn := normal_recode hT l
  rw [hn, det_mul, det_mul, IsUnit.mul_iff, IsUnit.mul_iff] at rank
  obtain ⟨⟨uT, uN⟩, uT'⟩ := rank
  have key (v z) : row (encodeReal c z) ⬝ᵥ (normal (recode c l))⁻¹ *ᵥ (T *ᵥ v) =
      row z ⬝ᵥ (normal l)⁻¹ *ᵥ v := by
    rw [hn, hT, Matrix.mul_inv_rev, Matrix.mul_inv_rev, mulVec_mulVec, mul_assoc, mul_assoc,
      nonsing_inv_mul _ uT, mul_one, ← mulVec_mulVec, ← vecMul_transpose, ← dotProduct_mulVec,
      mulVec_mulVec, mul_nonsing_inv _ uT', one_mulVec]
  refine ⟨uN, fun z => by rw [predict, moment_recode hT, key, predict], fun z => ?_⟩
  have := key (row z) z
  rwa [← hT] at this

theorem deviation_recode (c : Box) (l : Data) (rank : IsUnit (normal (recode c l)).det) :
    deviation (recode c l) = deviation l := by
  have h := (recode_fit c l rank).2.1
  simp only [deviation, recode, List.map_map, List.length_map, Function.comp_def] at h ⊢
  simp only [h]

/-! ### The checker's arithmetic -/

noncomputable def reals : Embedding ℝ where
  cast q := (q : ℝ)
  zero := Rat.cast_zero
  one := Rat.cast_one
  add := Rat.cast_add
  sub := Rat.cast_sub
  mul := Rat.cast_mul
  le := Rat.cast_le.2
  lt := Rat.cast_lt.2

theorem total_eq {n : ℕ} (f : Fin n → ℝ) : total f = ∑ i, f i := by
  induction n with
  | zero => simp [total]
  | succ n ih => rw [Fin.sum_univ_succ, ← ih]; rfl

theorem dot_eq {n : ℕ} (x y : Fin n → ℝ) : dot x y = x ⬝ᵥ y := total_eq _

theorem diff_eq {n : ℕ} (x y : Fin n → ℝ) : diff x y = fun i => x i - y i := rfl

theorem mv_eq {n p : ℕ} (X : Mat n p ℝ) (b : Fin p → ℝ) : mv X b = of X *ᵥ b :=
  funext fun _ => dot_eq _ _

theorem features_eq (z : Point ℝ) : features z = row z := by
  simp only [row, sq]
  ext i
  fin_cases i <;> rfl

section
variable {n : ℕ} {pts : Fin n → Point ℝ} {y : Fin n → ℝ} {B : Mat 10 10 ℝ}

theorem gram_eq : of (gram fun i => features (pts i)) =
    normal (List.ofFn fun i => (pts i, y i)) := by
  ext i j
  simp only [normal, List.map_ofFn, List.sum_ofFn, Matrix.sum_apply, Function.comp_apply,
    vecMulVec_apply, ← features_eq]
  exact total_eq _

theorem tr_eq : mv (tr fun i => features (pts i)) y =
    moment (List.ofFn fun i => (pts i, y i)) := by
  ext j
  simp only [moment, List.map_ofFn, List.sum_ofFn, Finset.sum_apply, Function.comp_apply,
    Pi.smul_apply, smul_eq_mul, ← features_eq, mul_comm (y _)]
  exact total_eq _

/-- A right inverse of the Gram matrix makes the checker's coefficients and leverage the
textbook ones. -/
theorem checked_fit (inv : RightInverse (fun i => features (pts i)) B) :
    let l := List.ofFn fun i => (pts i, y i)
    IsUnit (normal l).det ∧
      (∀ z, dot (features z) (beta (fun i => features (pts i)) B y) = predict l z) ∧
      ∀ z, leverage B (features z) = lev l z := by
  intro l
  have one : normal l * of B = 1 := by
    refine ext_of_mulVec_single fun i => ?_
    rw [← mulVec_mulVec, ← gram_eq, ← mv_eq, ← mv_eq, inv, one_mulVec]
  have hB := inv_eq_right_inv one
  refine ⟨(isUnit_iff_isUnit_det _).1 (IsUnit.of_mul_eq_one _ one), fun z => ?_, fun z => ?_⟩
  · rw [dot_eq, beta, mv_eq, tr_eq, features_eq, ← hB, predict]
  · rw [leverage, dot_eq, mv_eq, features_eq, ← hB, lev]

-- `p` is a variable here so that the kernel never unfolds `predict`.
private theorem residual_sum (p : Point ℝ → ℝ) :
    (fun i => y i - p (pts i)) ⬝ᵥ (fun i => y i - p (pts i)) =
      ((List.ofFn fun i => (pts i, y i)).map fun r => (r.2 - p r.1) ^ 2).sum := by
  rw [List.map_ofFn, List.sum_ofFn]
  simp only [dotProduct, Function.comp_apply, sq]

theorem rss_eq {b : Fin 10 → ℝ} {l : Data} (hp : ∀ z, dot (features z) b = predict l z) :
    rss (fun i => features (pts i)) y b =
      ((List.ofFn fun i => (pts i, y i)).map fun r => (r.2 - predict l r.1) ^ 2).sum := by
  have : mv (fun i => features (pts i)) b = fun i => predict l (pts i) :=
    funext fun i => hp (pts i)
  rw [rss, this, diff_eq, dot_eq]
  exact residual_sum _
end

/-- The checker's square-free comparison, with the square roots restored. -/
theorem root_form {m t v h : ℝ} (ht : 0 ≤ t) (hv : 0 ≤ v) (hh : 0 ≤ h)
    (a : Above m t (v * (1 + h))) : t * √v * √(1 + h) < m := by
  rw [mul_assoc]
  exact (above_iff m t _ (√v * √(1 + h)) ht (by positivity) (by
    have : √v * √(1 + h) * (√v * √(1 + h)) = v * (1 + h) := by
      rw [mul_mul_mul_comm, Real.mul_self_sqrt hv, Real.mul_self_sqrt (by linarith)]
    exact this)).1 a

private theorem lt_margin_upper {w limit p : ℝ} (h : w < margin .upper limit p) :
    p + w < limit := lt_sub_iff_add_lt'.1 (show w < limit - p from h)

private theorem lt_margin_lower {w limit p : ℝ} (h : w < margin .lower limit p) :
    limit < p - w := lt_sub_comm.1 (show w < p - limit from h)

theorem clears_of_above {side : Side} {limit q v p h : ℝ} {l : Data} {z : Point ℝ}
    (hq : 0 ≤ q) (hv : 0 ≤ v) (hh : 0 ≤ h) (dev : √v = deviation l) (hp : p = predict l z)
    (hl : h = lev l z) (a : Above (margin side limit p) q (v * (1 + h))) :
    Clears side limit l q z := by
  have root := root_form hq hv hh a
  rw [dev, hp, hl, ← halfWidth] at root
  unfold Clears
  generalize halfWidth l q z = w at root ⊢
  generalize predict l z = u at root ⊢
  cases side with
  | upper => exact lt_margin_upper root
  | lower => exact lt_margin_lower root

end Spike.Linear.Live
