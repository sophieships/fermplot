import Bareiss
import Mathlib.Algebra.GCDMonoid.Finset
import Mathlib.Algebra.GCDMonoid.Nat

/-! The full exact path of `certificates.efficiency` for D efficiency. -/

namespace Planner

open Matrix Finset

variable {ι m f e : Type*} [Fintype ι] [Fintype m] [Fintype f] [Fintype e] {p : ℕ}

/-- `math.gcd(determinant, *adj.flat)`. -/
def factor (a : Matrix (Fin p) (Fin p) ℤ) (d : ℤ) : ℤ :=
  (Nat.gcd d.natAbs (univ.gcd fun ij : Fin p × Fin p ↦ (a ij.1 ij.2).natAbs) : ℕ)

/-- The exact D fraction before `_down`, or `none` when elimination rejects the design. -/
def dFraction [Nonempty ι] (D : Matrix m (Fin p) ℤ) (F : Matrix f (Fin p) ℤ)
    (X : Matrix ι (Fin p) ℤ) (k : ℤ) : Option ℚ :=
  (adjugate (Dᵀ * D)).map fun r ↦
    dRatio (r.1.map (·.fdiv (factor r.1 r.2))) (Fᵀ * F) (r.2.fdiv (factor r.1 r.2)) X k

theorem dFraction_spec [Nonempty ι] {D : Matrix m (Fin p) ℤ} {F : Matrix f (Fin p) ℤ}
    {X : Matrix ι (Fin p) ℤ} {k : ℤ} {b : ℚ} (h : dFraction D F X k = some b) :
    ∃ (G : Matrix (Fin p) (Fin p) ℤ) (d : ℤ), 0 < d ∧ Dᵀ * D * G = d • 1 ∧
      b = dRatio G (Fᵀ * F) d X k := by
  obtain ⟨⟨a, d⟩, had, rfl⟩ := Option.map_eq_some_iff.mp h
  obtain ⟨hd, hm⟩ := adjugate_mul_eq had
  have hg : 0 < factor a d :=
    Int.natCast_pos.mpr (Nat.gcd_pos_of_pos_left _ (Int.natAbs_pos.mpr hd.ne'))
  have hgd : factor a d ∣ d := Int.natCast_dvd.mpr (Nat.gcd_dvd_left _ _)
  have hga (i j) : factor a d ∣ a i j := Int.natCast_dvd.mpr
    ((Nat.gcd_dvd_right _ _).trans
      (gcd_dvd (f := fun ij : Fin p × Fin p ↦ (a ij.1 ij.2).natAbs) (mem_univ (i, j))))
  obtain ⟨h1, h2⟩ := reduced_mul_eq hd hm hg hgd hga
  exact ⟨_, _, h1, h2, rfl⟩

/-- Every nonnegative value at or below the shipped exact fraction is a lower bound on
D efficiency against each full-rank fractional competitor on the pool. -/
theorem dFraction_bound [Nonempty ι] [NeZero p]
    {D : Matrix m (Fin p) ℤ} {F : Matrix f (Fin p) ℤ} {X : Matrix ι (Fin p) ℤ}
    {design : Matrix m (Fin p) ℝ} {fixed : Matrix f (Fin p) ℝ}
    {candidates : Matrix ι (Fin p) ℝ}
    {s : ℝ} (hs : 0 < s) (hD : real D = s • design) (hF : real F = s • fixed)
    (hX : real X = s • candidates) {k : ℤ} {b : ℚ} (hb : dFraction D F X k = some b)
    {w : ι → ℝ} (hw : ∀ i, 0 ≤ w i) (hk : ∑ i, w i ≤ k)
    (hrank : 0 < (competitor (fixedᵀ * fixed) candidates w).det)
    {q : ℝ} (hq : 0 ≤ q) (hle : q ≤ b) :
    q ≤ dEfficiency (designᵀ * design) (competitor (fixedᵀ * fixed) candidates w) := by
  obtain ⟨G, d, hd, hG, rfl⟩ := dFraction_spec hb
  exact shipped_bound hs hD hF hX hd hG hw hk hrank hq hle

/-- When the design consists of the fixed rows and `k` pool rows, the denominator is
positive and the fraction lies in `(0, 1]`. -/
theorem dFraction_mem [Nonempty ι] [NeZero p]
    {D : Matrix m (Fin p) ℤ} {F : Matrix f (Fin p) ℤ} {X : Matrix ι (Fin p) ℤ}
    (c : e → ι) (hsplit : Dᵀ * D = Fᵀ * F + (X.submatrix c id)ᵀ * X.submatrix c id)
    {b : ℚ} (hb : dFraction D F X (Fintype.card e) = some b) : 0 < b ∧ b ≤ 1 := by
  classical
  obtain ⟨G, d, hd, hG, rfl⟩ := dFraction_spec hb
  have hA := gram_posDef D hd hG
  have hGr : real (Dᵀ * D) * real G = (d : ℝ) • 1 := by
    rw [← real_mul, hG]
    ext i j
    change (((d • (1 : Matrix (Fin p) (Fin p) ℤ)) i j : ℤ) : ℝ) = _
    rw [Matrix.smul_apply, Matrix.smul_apply, Matrix.one_apply, Matrix.one_apply]
    split_ifs <;> simp
  have hGi := eq_smul_inv hA hGr
  have hd' : (0 : ℝ) < d := Int.cast_pos.mpr hd
  have hpsd : (real G).PosSemidef := hGi ▸ hA.inv.posSemidef.smul hd'.le
  let w : ι → ℝ := fun i ↦ ∑ a : e, if c a = i then 1 else 0
  have hself : competitor (real (Fᵀ * F)) (real X) w = real (Dᵀ * D) := by
    rw [competitor, hsplit]
    ext i j
    simp only [w, sum_smul, Matrix.add_apply, Matrix.sum_apply, Matrix.smul_apply]
    rw [sum_comm]
    simp [vecMulVec_apply, Matrix.mul_apply]
  have ht := trace_competitor_le hpsd (real (Fᵀ * F)) (real X) (w := w)
    (k := (Fintype.card e : ℤ)) (fun i ↦ sum_nonneg fun _ _ ↦ by split_ifs <;> simp)
    (by simp only [w]; rw [sum_comm]; simp)
  have hsym : (Fᵀ * F)ᵀ = Fᵀ * F := by rw [transpose_mul, transpose_transpose]
  rw [hself, trace_mul_comm, hGr, trace_smul, trace_one, ← integerLimit_cast _ _ hsym,
    smul_eq_mul, mul_comm] at ht
  have hle : (Fintype.card (Fin p) : ℤ) * d ≤
      integerLimit G (Fᵀ * F) X (Fintype.card e) := by exact_mod_cast ht
  have hpos : 0 < (Fintype.card (Fin p) : ℤ) * d :=
    mul_pos (by exact_mod_cast Fintype.card_pos) hd
  have hl := hpos.trans_le hle
  rw [dRatio]
  exact ⟨div_pos (by exact_mod_cast hpos) (by exact_mod_cast hl),
    (div_le_one (by exact_mod_cast hl)).mpr (by exact_mod_cast hle)⟩

end Planner
