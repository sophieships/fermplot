import Determinant

/-! The integer formula in `certificates.efficiency` bounds D efficiency. -/

namespace Planner

open Matrix Finset

variable {n ι m f : Type*} [Fintype n] [DecidableEq n] [Fintype ι] [Fintype m] [Fintype f]

/-- `limit(gradient)`: `(G * H).sum() + k * ((X @ G) * X).sum(axis=1).max()`. -/
def integerLimit [Nonempty ι] (G H : Matrix n n ℤ) (X : Matrix ι n ℤ) (k : ℤ) : ℤ :=
  (∑ i, ∑ j, G i j * H i j) +
    k * univ.sup' univ_nonempty fun x ↦ ∑ j, (X * G) x j * X x j

/-- The exact fraction passed to `_down` for D efficiency. -/
def dRatio [Nonempty ι] (G H : Matrix n n ℤ) (d : ℤ) (X : Matrix ι n ℤ) (k : ℤ) : ℚ :=
  ((Fintype.card n * d : ℤ) : ℚ) / (integerLimit G H X k : ℚ)

/-- Integers cast entrywise into the reals. -/
abbrev real {a b : Type*} (R : Matrix a b ℤ) : Matrix a b ℝ := R.map (Int.cast : ℤ → ℝ)

omit [DecidableEq n] in
theorem real_mul {a b : Type*} (R : Matrix a n ℤ) (S : Matrix n b ℤ) :
    real (R * S) = real R * real S := Matrix.map_mul (f := Int.castRingHom ℝ)

omit [Fintype n] [DecidableEq n] in
theorem real_gram {R : Matrix m n ℤ} {r : Matrix m n ℝ} {s : ℝ} (h : real R = s • r) :
    real (Rᵀ * R) = (s * s) • (rᵀ * r) := by
  have ht : real Rᵀ = (real R)ᵀ := rfl
  rw [real_mul, ht, h, transpose_smul, Matrix.smul_mul, Matrix.mul_smul, smul_smul]

omit [DecidableEq n] in
theorem integerLimit_cast [Nonempty ι] (G H : Matrix n n ℤ) (hH : Hᵀ = H)
    (X : Matrix ι n ℤ) (k : ℤ) :
    (integerLimit G H X k : ℝ) = limit (real G) (real H) (real X) k := by
  have hsup (g : ι → ℤ) : ((univ.sup' univ_nonempty g : ℤ) : ℝ) =
      univ.sup' univ_nonempty fun i ↦ (g i : ℝ) := by
    apply le_antisymm
    · obtain ⟨i, -, hi⟩ := exists_mem_eq_sup' univ_nonempty g
      rw [hi]
      exact le_sup' (fun i ↦ (g i : ℝ)) (mem_univ i)
    · exact sup'_le _ _ fun i hi ↦ by exact_mod_cast le_sup' g hi
  have htr : (real G * real H).trace = ∑ i, ∑ j, (G i j : ℝ) * H i j := by
    simp only [trace, Matrix.diag, Matrix.mul_apply, map_apply]
    refine sum_congr rfl fun i _ ↦ sum_congr rfl fun j _ ↦ ?_
    rw [← congrFun (congrFun hH i) j, transpose_apply]
  have hs (x : ι) : real X x ⬝ᵥ real G *ᵥ real X x =
      ((∑ j, (X * G) x j * X x j : ℤ) : ℝ) := by
    rw [dotProduct_mulVec]
    simp [dotProduct, vecMul, Matrix.mul_apply]
  unfold integerLimit limit
  simp only [htr, hs, ← hsup]
  push_cast
  rfl

/-- A positive multiple of the inverse certifies positive definiteness of a Gram matrix. -/
theorem gram_posDef (D : Matrix m n ℤ) {G : Matrix n n ℤ} {d : ℤ} (hd : 0 < d)
    (hG : Dᵀ * D * G = d • 1) : (real (Dᵀ * D)).PosDef := by
  have hs : (real (Dᵀ * D)).PosSemidef := by
    have h := posSemidef_conjTranspose_mul_self (real D)
    rw [conjTranspose_eq_transpose_of_trivial] at h
    rw [real_mul]
    exact h
  refine hs.posDef_iff_det_ne_zero.mpr fun h ↦ ?_
  have hi : (Dᵀ * D).det = 0 := by
    have : ((Dᵀ * D).det : ℝ) = 0 := by rw [← h]; exact Int.cast_det _
    exact_mod_cast this
  have hz := congrArg det hG
  rw [det_mul, hi, zero_mul, det_smul, det_one, mul_one] at hz
  exact (pow_pos hd _).ne hz

/-- The shipped D bound in power form. `integer_rows` supplies a common scale `s`, with
`design = D / s`, `fixed = F / s` and `candidates = X / s`. -/
theorem shipped_pow_bound [Nonempty ι] [Nonempty n]
    {D : Matrix m n ℤ} {F : Matrix f n ℤ} {X : Matrix ι n ℤ}
    {design : Matrix m n ℝ} {fixed : Matrix f n ℝ} {candidates : Matrix ι n ℝ}
    {s : ℝ} (hs : 0 < s) (hD : real D = s • design) (hF : real F = s • fixed)
    (hX : real X = s • candidates)
    {adj : Matrix n n ℤ} {d : ℤ} (hd : 0 < d) (hadj : Dᵀ * D * adj = d • 1)
    {k : ℤ} {w : ι → ℝ} (hw : ∀ i, 0 ≤ w i) (hk : ∑ i, w i ≤ k)
    {q : ℝ} (hq : 0 ≤ q) (hle : q ≤ dRatio adj (Fᵀ * F) d X k) :
    q ^ Fintype.card n * (competitor (fixedᵀ * fixed) candidates w).det ≤
      (designᵀ * design).det := by
  have hG : real (Dᵀ * D) * real adj = (d : ℝ) • 1 := by
    rw [← real_mul, hadj]
    ext i j
    change (((d • (1 : Matrix n n ℤ)) i j : ℤ) : ℝ) = _
    rw [Matrix.smul_apply, Matrix.smul_apply, Matrix.one_apply, Matrix.one_apply]
    split_ifs <;> simp
  have hH : (real (Fᵀ * F)).PosSemidef := by
    rw [real_gram hF]
    have h := posSemidef_conjTranspose_mul_self fixed
    rw [conjTranspose_eq_transpose_of_trivial] at h
    exact h.smul (mul_self_nonneg s)
  have hsym : (Fᵀ * F)ᵀ = Fᵀ * F := by rw [transpose_mul, transpose_transpose]
  have hle' : q ≤ Fintype.card n * d / limit (real adj) (real (Fᵀ * F)) (real X) k := by
    rw [← integerLimit_cast _ _ hsym]
    simpa [dRatio] using hle
  have h := ratio_pow_mul_det_le (gram_posDef D hd hadj) (Int.cast_pos.mpr hd) hG hH
    (real X) hw hk hq hle'
  have hM : competitor (real (Fᵀ * F)) (real X) w =
      (s * s) • competitor (fixedᵀ * fixed) candidates w := by
    rw [competitor, competitor, real_gram hF, hX, smul_add, smul_sum]
    congr 1
    refine sum_congr rfl fun i _ ↦ ?_
    ext a b
    simp [vecMulVec_apply]
    ring
  rw [hM, real_gram hD, det_smul, det_smul, mul_left_comm] at h
  exact le_of_mul_le_mul_left h (by positivity)

/-- Every value at or below the exact shipped fraction, including its downward rounding,
bounds D efficiency against every full-rank fractional competitor. -/
theorem shipped_bound [Nonempty ι] [Nonempty n]
    {D : Matrix m n ℤ} {F : Matrix f n ℤ} {X : Matrix ι n ℤ}
    {design : Matrix m n ℝ} {fixed : Matrix f n ℝ} {candidates : Matrix ι n ℝ}
    {s : ℝ} (hs : 0 < s) (hD : real D = s • design) (hF : real F = s • fixed)
    (hX : real X = s • candidates)
    {adj : Matrix n n ℤ} {d : ℤ} (hd : 0 < d) (hadj : Dᵀ * D * adj = d • 1)
    {k : ℤ} {w : ι → ℝ} (hw : ∀ i, 0 ≤ w i) (hk : ∑ i, w i ≤ k)
    (hrank : 0 < (competitor (fixedᵀ * fixed) candidates w).det)
    {q : ℝ} (hq : 0 ≤ q) (hle : q ≤ dRatio adj (Fᵀ * F) d X k) :
    q ≤ dEfficiency (designᵀ * design) (competitor (fixedᵀ * fixed) candidates w) :=
  le_dEfficiency hrank hq (shipped_pow_bound hs hD hF hX hd hadj hw hk hq hle)

end Planner
