import Mathlib.Analysis.Matrix.PosDef
import Mathlib.Analysis.Matrix.Order
import Mathlib.Analysis.Matrix.Spectrum
import Mathlib.Analysis.MeanInequalities
import Mathlib.LinearAlgebra.Matrix.NonsingularInverse
import Mathlib.Tactic.Linarith
import Mathlib.Tactic.Ring
import Mathlib.Tactic.FieldSimp
import Mathlib.Tactic.Positivity

/-! A sensitivity bound on the determinant of every fractional competitor. -/

namespace Planner

open Matrix Finset

variable {n ι : Type*} [Fintype n] [DecidableEq n] [Fintype ι]

omit [DecidableEq n] in
/-- Arithmetic–geometric mean inequality as a power bound, including zero terms. -/
theorem prod_le_mean_pow (z : n → ℝ) (hz : ∀ i, 0 ≤ z i) :
    ∏ i, z i ≤ ((∑ i, z i) / Fintype.card n) ^ Fintype.card n := by
  rcases isEmpty_or_nonempty n with hn | hn
  · simp
  have hc : (Fintype.card n : ℝ) ≠ 0 := by exact_mod_cast Fintype.card_ne_zero
  have h := Real.geom_mean_le_arith_mean_weighted univ
    (fun _ : n ↦ (Fintype.card n : ℝ)⁻¹) z (fun _ _ ↦ by positivity)
    (by simp [hc]) (fun i _ ↦ hz i)
  have hp := pow_le_pow_left₀
    (prod_nonneg fun i _ ↦ Real.rpow_nonneg (hz i) _) h (Fintype.card n)
  rw [← prod_pow, prod_congr rfl fun i _ ↦
    Real.rpow_inv_natCast_pow (hz i) Fintype.card_ne_zero, ← mul_sum] at hp
  rwa [div_eq_inv_mul]

theorem det_le_mean_trace {N : Matrix n n ℝ} (hN : N.PosSemidef) :
    N.det ≤ (N.trace / Fintype.card n) ^ Fintype.card n := by
  rw [hN.1.det_eq_prod_eigenvalues, hN.1.trace_eq_sum_eigenvalues]
  simpa using prod_le_mean_pow _ hN.eigenvalues_nonneg

open scoped MatrixOrder in
theorem exists_factor {G : Matrix n n ℝ} (hG : G.PosSemidef) : ∃ C, G = Cᴴ * C :=
  CStarAlgebra.nonneg_iff_eq_star_mul_self.mp hG.nonneg

theorem trace_mul_nonneg {G M : Matrix n n ℝ} (hG : G.PosSemidef) (hM : M.PosSemidef) :
    0 ≤ (G * M).trace := by
  obtain ⟨C, rfl⟩ := exists_factor hG
  have h := (hM.mul_mul_conjTranspose_same C).trace_nonneg
  rwa [trace_mul_comm, ← Matrix.mul_assoc] at h

/-- Congruence by a square factor of `A⁻¹` turns the trace into a mean eigenvalue. -/
theorem det_le_trace_inv {A M : Matrix n n ℝ} (hA : A.PosDef) (hM : M.PosSemidef) :
    M.det ≤ A.det * ((A⁻¹ * M).trace / Fintype.card n) ^ Fintype.card n := by
  obtain ⟨C, hC⟩ := exists_factor hA.inv.posSemidef
  have hdet : C.det * C.det * A.det = 1 := by
    have h := congrArg det (nonsing_inv_mul A ((isUnit_iff_isUnit_det A).mp hA.isUnit))
    rw [hC, det_mul, det_mul, det_conjTranspose, det_one] at h
    simpa using h
  have h := det_le_mean_trace (hM.mul_mul_conjTranspose_same C)
  have ht : (C * M * Cᴴ).trace = (A⁻¹ * M).trace := by
    rw [trace_mul_comm, hC, Matrix.mul_assoc]
  rw [ht, det_mul, det_mul, det_conjTranspose, star_trivial] at h
  calc M.det = A.det * (C.det * M.det * C.det) := by linear_combination (-M.det) * hdet
    _ ≤ _ := mul_le_mul_of_nonneg_left h hA.det_pos.le

/-- Fixed prior information plus weighted outer products of finite pool rows. -/
noncomputable def competitor (H : Matrix n n ℝ) (X : Matrix ι n ℝ) (w : ι → ℝ) :
    Matrix n n ℝ :=
  H + ∑ i, w i • vecMulVec (X i) (X i)

omit [Fintype n] [DecidableEq n] in
theorem competitor_posSemidef {H : Matrix n n ℝ} (hH : H.PosSemidef) (X : Matrix ι n ℝ)
    {w : ι → ℝ} (hw : ∀ i, 0 ≤ w i) : (competitor H X w).PosSemidef := by
  refine hH.add (posSemidef_sum _ fun i _ ↦ ?_)
  simpa using (posSemidef_vecMulVec_self_star (X i)).smul (hw i)

/-- `L(G) = tr(G H) + k maxₓ xᵀ G x`. -/
noncomputable def limit [Nonempty ι] (G H : Matrix n n ℝ) (X : Matrix ι n ℝ) (k : ℝ) : ℝ :=
  (G * H).trace + k * univ.sup' univ_nonempty fun i ↦ X i ⬝ᵥ G *ᵥ X i

theorem trace_competitor (G H : Matrix n n ℝ) (X : Matrix ι n ℝ) (w : ι → ℝ) :
    (G * competitor H X w).trace = (G * H).trace + ∑ i, w i * (X i ⬝ᵥ G *ᵥ X i) := by
  simp [competitor, Matrix.mul_add, Matrix.mul_sum, trace_sum, mul_vecMulVec,
    trace_vecMulVec, dotProduct_comm]

/-- The support bound holds for every nonnegative allocation with total weight at most `k`. -/
theorem trace_competitor_le [Nonempty ι] {G : Matrix n n ℝ} (hG : G.PosSemidef)
    (H : Matrix n n ℝ) (X : Matrix ι n ℝ) {w : ι → ℝ} {k : ℝ}
    (hw : ∀ i, 0 ≤ w i) (hk : ∑ i, w i ≤ k) :
    (G * competitor H X w).trace ≤ limit G H X k := by
  let f : ι → ℝ := fun i ↦ X i ⬝ᵥ G *ᵥ X i
  have hf (i : ι) : f i ≤ univ.sup' univ_nonempty f := le_sup' f (mem_univ i)
  have h0 : 0 ≤ univ.sup' univ_nonempty f :=
    le_trans (by simpa using hG.dotProduct_mulVec_nonneg (X (Classical.arbitrary ι))) (hf _)
  rw [trace_competitor, limit]
  gcongr
  calc ∑ i, w i * f i ≤ ∑ i, w i * univ.sup' univ_nonempty f :=
        sum_le_sum fun i _ ↦ mul_le_mul_of_nonneg_left (hf i) (hw i)
    _ = (∑ i, w i) * univ.sup' univ_nonempty f := (sum_mul ..).symm
    _ ≤ k * univ.sup' univ_nonempty f := mul_le_mul_of_nonneg_right hk h0

/-- `det M ≤ det A · (L(A⁻¹)/p)^p` for each fractional competitor `M`. -/
theorem det_competitor_le [Nonempty ι] {A H : Matrix n n ℝ} (hA : A.PosDef)
    (hH : H.PosSemidef) (X : Matrix ι n ℝ) {w : ι → ℝ} {k : ℝ}
    (hw : ∀ i, 0 ≤ w i) (hk : ∑ i, w i ≤ k) :
    (competitor H X w).det ≤
      A.det * (limit A⁻¹ H X k / Fintype.card n) ^ Fintype.card n := by
  have hM := competitor_posSemidef hH X hw
  refine (det_le_trace_inv hA hM).trans (mul_le_mul_of_nonneg_left ?_ hA.det_pos.le)
  have h0 := trace_mul_nonneg hA.inv.posSemidef hM
  gcongr
  exact trace_competitor_le hA.inv.posSemidef H X hw hk

theorem eq_smul_inv {A G : Matrix n n ℝ} (hA : A.PosDef) {d : ℝ} (hG : A * G = d • 1) :
    G = d • A⁻¹ := by
  rw [← nonsing_inv_mul_cancel_left A G ((isUnit_iff_isUnit_det A).mp hA.isUnit), hG,
    Matrix.mul_smul, Matrix.mul_one]

/-- The same bound from a checked multiple `G = d A⁻¹`. -/
theorem det_competitor_le_of_mul_eq [Nonempty ι] {A G H : Matrix n n ℝ} (hA : A.PosDef)
    {d : ℝ} (hd : 0 < d) (hG : A * G = d • 1)
    (hH : H.PosSemidef) (X : Matrix ι n ℝ) {w : ι → ℝ} {k : ℝ}
    (hw : ∀ i, 0 ≤ w i) (hk : ∑ i, w i ≤ k) :
    0 ≤ limit G H X k ∧ (competitor H X w).det ≤
      A.det * (limit G H X k / (Fintype.card n * d)) ^ Fintype.card n := by
  have hGi := eq_smul_inv hA hG
  have hp : G.PosSemidef := hGi ▸ hA.inv.posSemidef.smul hd.le
  have hM := competitor_posSemidef hH X hw
  have h0 := trace_mul_nonneg hp hM
  have hl := trace_competitor_le hp H X hw hk
  refine ⟨h0.trans hl, (det_le_trace_inv hA hM).trans
    (mul_le_mul_of_nonneg_left ?_ hA.det_pos.le)⟩
  have ht : (A⁻¹ * competitor H X w).trace = (G * competitor H X w).trace / d := by
    rw [hGi, Matrix.smul_mul, trace_smul, smul_eq_mul, mul_div_cancel_left₀ _ hd.ne']
  rw [ht, div_div, mul_comm d]
  gcongr

/-- Any nonnegative `q ≤ p d / L(G)` satisfies `q^p det M ≤ det A`. -/
theorem ratio_pow_mul_det_le [Nonempty ι] [Nonempty n] {A G H : Matrix n n ℝ}
    (hA : A.PosDef) {d : ℝ} (hd : 0 < d) (hG : A * G = d • 1)
    (hH : H.PosSemidef) (X : Matrix ι n ℝ) {w : ι → ℝ} {k q : ℝ}
    (hw : ∀ i, 0 ≤ w i) (hk : ∑ i, w i ≤ k) (hq : 0 ≤ q)
    (hle : q ≤ Fintype.card n * d / limit G H X k) :
    q ^ Fintype.card n * (competitor H X w).det ≤ A.det := by
  obtain ⟨hl, h⟩ := det_competitor_le_of_mul_eq hA hd hG hH X hw hk
  have hc : (0 : ℝ) < Fintype.card n * d := by
    have : (0 : ℝ) < Fintype.card n := by exact_mod_cast Fintype.card_pos
    positivity
  have hql : q * (limit G H X k / (Fintype.card n * d)) ≤ 1 := by
    rw [← mul_div_assoc, div_le_one hc]
    exact mul_le_of_le_div₀ hc.le hl hle
  calc q ^ Fintype.card n * (competitor H X w).det
      ≤ q ^ Fintype.card n *
          (A.det * (limit G H X k / (Fintype.card n * d)) ^ Fintype.card n) := by gcongr
    _ = A.det * (q * (limit G H X k / (Fintype.card n * d))) ^ Fintype.card n := by
        rw [mul_pow]; ring
    _ ≤ A.det * 1 := by
        refine mul_le_mul_of_nonneg_left (pow_le_one₀ (by positivity) hql) hA.det_pos.le
    _ = A.det := mul_one _

/-- D efficiency `(det A / det M)^(1/p)` of a design against one competitor. -/
noncomputable def dEfficiency (A M : Matrix n n ℝ) : ℝ :=
  (A.det / M.det) ^ (Fintype.card n : ℝ)⁻¹

theorem le_dEfficiency [Nonempty n] {A M : Matrix n n ℝ} (hM : 0 < M.det) {q : ℝ}
    (hq : 0 ≤ q) (h : q ^ Fintype.card n * M.det ≤ A.det) : q ≤ dEfficiency A M := by
  rw [← Real.pow_rpow_inv_natCast hq (Fintype.card_ne_zero (α := n)), dEfficiency]
  gcongr
  exact (le_div_iff₀ hM).mpr h

end Planner
