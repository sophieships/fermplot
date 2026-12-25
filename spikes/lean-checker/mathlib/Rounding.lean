import Certificate
import Nearest

/-! From the exact fraction to the binary64 value `_down` returns. -/

namespace Planner

open Matrix Finset Spike.Linear

/-- `_down`: round to nearest, then step to the next float toward zero if that overshoots. -/
def Down (exact r : ℚ) : Prop :=
  ∃ y, RoundsTiesToEven exact y ∧
    if exact < y then IsGreatest {z | Finite64 z ∧ z < y} r else r = y

theorem Down.bounds {exact r : ℚ} (h : Down exact r) (h0 : 0 ≤ exact) :
    0 ≤ r ∧ r ≤ exact := by
  obtain ⟨y, hy, hr⟩ := h
  have hzero : Finite64 0 := ⟨0, 0, by decide, by decide, by decide, by simp⟩
  have habs (x : ℚ) : x.abs = |x| := by
    rcases le_total 0 x with h | h
    · rw [Rat.abs_of_nonneg h, abs_of_nonneg h]
    · rw [Rat.abs_of_nonpos h, abs_of_nonpos h]
  have near (z : ℚ) (hz : Finite64 z) : |exact - y| ≤ |exact - z| := by
    simpa only [habs] using hy.nearest z hz
  split_ifs at hr with hlt
  · obtain ⟨⟨hf, hry⟩, hmax⟩ := hr
    refine ⟨hmax ⟨hzero, h0.trans_lt hlt⟩, not_lt.mp fun hxr ↦ ?_⟩
    have := near r hf
    rw [abs_of_neg (sub_neg.mpr hlt), abs_of_neg (sub_neg.mpr hxr)] at this
    linarith
  · subst hr
    refine ⟨not_lt.mp fun hneg ↦ ?_, not_lt.mp hlt⟩
    have := near 0 hzero
    rw [abs_of_nonneg (by linarith), abs_of_nonneg (by linarith)] at this
    linarith

variable {ι m f e : Type*} [Fintype ι] [Fintype m] [Fintype f] [Fintype e] {p : ℕ}

omit [Fintype ι] in
theorem gram_split (F : Matrix f (Fin p) ℤ) (X : Matrix ι (Fin p) ℤ) (c : e → ι)
    (σ : m ≃ f ⊕ e) {D : Matrix m (Fin p) ℤ}
    (hD : D = (fromRows F (X.submatrix c id)).submatrix σ id) :
    Dᵀ * D = Fᵀ * F + (X.submatrix c id)ᵀ * X.submatrix c id := by
  subst hD
  ext i j
  simp only [Matrix.mul_apply, transpose_apply, submatrix_apply, Matrix.add_apply, id]
  rw [σ.sum_comp fun r ↦ fromRows F (X.submatrix c id) r i * fromRows F (X.submatrix c id) r j]
  simp

/-- The reported D bound. The design holds the fixed rows and `k = |e|` pool rows in any
order. `D`, `F` and `X` are the integer rows at the common scale `s`. The reported `r`
lies in `[0, 1]` and bounds D efficiency against every full-rank competitor made of the
fixed information plus nonnegative pool weights totaling at most `k`. -/
theorem reported_bound [Nonempty ι] [NeZero p]
    {D : Matrix m (Fin p) ℤ} {F : Matrix f (Fin p) ℤ} {X : Matrix ι (Fin p) ℤ}
    {design : Matrix m (Fin p) ℝ} {fixed : Matrix f (Fin p) ℝ}
    {candidates : Matrix ι (Fin p) ℝ}
    {s : ℝ} (hs : 0 < s) (hD : real D = s • design) (hF : real F = s • fixed)
    (hX : real X = s • candidates) (c : e → ι) (σ : m ≃ f ⊕ e)
    (hrows : D = (fromRows F (X.submatrix c id)).submatrix σ id)
    {b r : ℚ} (hb : dFraction D F X (Fintype.card e) = some b) (hr : Down b r) :
    0 ≤ r ∧ r ≤ 1 ∧ ∀ w : ι → ℝ, (∀ i, 0 ≤ w i) → ∑ i, w i ≤ Fintype.card e →
      0 < (competitor (fixedᵀ * fixed) candidates w).det →
      (r : ℝ) ≤ dEfficiency (designᵀ * design) (competitor (fixedᵀ * fixed) candidates w) := by
  obtain ⟨hb0, hb1⟩ := dFraction_mem c (gram_split F X c σ hrows) hb
  obtain ⟨h0, h1⟩ := hr.bounds hb0.le
  exact ⟨h0, h1.trans hb1, fun w hw hk hrank ↦ dFraction_bound hs hD hF hX hb hw
    (by exact_mod_cast hk) hrank (by exact_mod_cast h0) (by exact_mod_cast h1)⟩

end Planner
