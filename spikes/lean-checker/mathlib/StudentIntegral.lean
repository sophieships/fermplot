import Mathlib.Analysis.SpecialFunctions.Integrals.Basic
import Mathlib.Analysis.SpecialFunctions.Trigonometric.ArctanDeriv
import Mathlib.MeasureTheory.Integral.IntervalIntegral.FundThmCalculus

/-!
# Integrals behind the Student t quantile

Substituting `x = √ν tan θ` turns the unnormalized Student t density with `ν` degrees of freedom
into `cos θ ^ (ν - 1)`. This file proves the recurrence for that integral, its strict monotonicity,
the substitution itself, and that the one-sided 95% equation has exactly one positive solution.
-/

open Set Filter Topology

namespace Student

/-- `∫₀^θ cos a ^ n da`. -/
noncomputable def mass (n : ℕ) (θ : ℝ) : ℝ := ∫ a in (0 : ℝ)..θ, Real.cos a ^ n

/-- The recurrence for `mass n θ`, with `s` and `c` in place of `sin θ` and `cos θ`. -/
noncomputable def integral (θ s c : ℝ) : ℕ → ℝ
  | 0 => θ
  | 1 => s
  | n + 2 => (((n : ℝ) + 1) * integral θ s c n + s * c ^ (n + 1)) / ((n : ℝ) + 2)

/-! ### The recurrence -/

theorem mass_add_two (n : ℕ) (θ : ℝ) :
    mass (n + 2) θ =
      (((n : ℝ) + 1) * mass n θ + Real.sin θ * Real.cos θ ^ (n + 1)) / ((n : ℝ) + 2) := by
  unfold mass
  rw [integral_cos_pow, Real.sin_zero]
  ring

theorem mass_eq (n : ℕ) (θ : ℝ) : mass n θ = integral θ (Real.sin θ) (Real.cos θ) n := by
  induction n using Nat.twoStepInduction with
  | zero => simp [mass, integral]
  | one => simp [mass, integral]
  | more n ih _ => rw [mass_add_two, ih, integral]

/-- At `π / 2` the boundary term vanishes, so the normalizer needs only `π / 2` and `1`. -/
theorem mass_pi_div_two (n : ℕ) : mass n (Real.pi / 2) = integral (Real.pi / 2) 1 0 n := by
  simpa using mass_eq n (Real.pi / 2)

/-- Angle form of the recurrence at `θ = arctan r`: `s = r / √(1 + r²)` and `c = 1 / √(1 + r²)`. -/
theorem mass_arctan (n : ℕ) (r : ℝ) :
    mass n (Real.arctan r) =
      integral (Real.arctan r) (r / √(1 + r ^ 2)) (1 / √(1 + r ^ 2)) n := by
  rw [mass_eq, Real.sin_arctan, Real.cos_arctan]

/-- The recurrence at `θ = arctan (x / √ν)` with `s = √(x² / (ν + x²))` and `c = √(ν / (ν + x²))`,
the radicals that `check_quantiles.py` encloses. -/
theorem mass_arctan_scaled (n : ℕ) {df : ℕ} (hdf : 0 < df) {x : ℝ} (hx : 0 ≤ x) :
    mass n (Real.arctan (x / √df)) =
      integral (Real.arctan (x / √df)) √(x ^ 2 / (df + x ^ 2)) √(df / (df + x ^ 2)) n := by
  have hd : (0 : ℝ) < df := Nat.cast_pos.2 hdf
  have hr : 0 < √(df : ℝ) := Real.sqrt_pos.2 hd
  have hb : √(1 + (x / √df) ^ 2) = √(df + x ^ 2) / √df := by
    rw [div_pow, Real.sq_sqrt hd.le, ← Real.sqrt_div (by positivity)]
    congr 1
    field_simp
  have hs : 0 < √(df + x ^ 2) := Real.sqrt_pos.2 (by positivity)
  rw [mass_arctan, hb, Real.sqrt_div (by positivity), Real.sqrt_div hd.le, Real.sqrt_sq hx]
  congr 1 <;> field_simp

/-! ### Monotonicity and positivity -/

@[simp] theorem mass_zero_right (n : ℕ) : mass n 0 = 0 := by simp [mass]

theorem hasDerivAt_mass (n : ℕ) (θ : ℝ) : HasDerivAt (mass n) (Real.cos θ ^ n) θ :=
  ((Real.continuous_cos.pow n).integral_hasStrictDerivAt 0 θ).hasDerivAt

theorem continuous_mass (n : ℕ) : Continuous (mass n) :=
  continuous_iff_continuousAt.2 fun θ => (hasDerivAt_mass n θ).continuousAt

theorem mass_strictMonoOn_symm (n : ℕ) :
    StrictMonoOn (mass n) (Icc (-(Real.pi / 2)) (Real.pi / 2)) := by
  refine strictMonoOn_of_deriv_pos (convex_Icc _ _) (continuous_mass n).continuousOn fun θ hθ => ?_
  rw [interior_Icc] at hθ
  rw [(hasDerivAt_mass n θ).deriv]
  exact pow_pos (Real.cos_pos_of_mem_Ioo hθ) n

theorem mass_strictMonoOn (n : ℕ) : StrictMonoOn (mass n) (Icc 0 (Real.pi / 2)) :=
  (mass_strictMonoOn_symm n).mono (Icc_subset_Icc_left (by linarith [Real.pi_pos]))

theorem mass_pi_div_two_pos (n : ℕ) : 0 < mass n (Real.pi / 2) := by
  have h : (0 : ℝ) < Real.pi / 2 := by linarith [Real.pi_pos]
  simpa using mass_strictMonoOn n (left_mem_Icc.2 h.le) (right_mem_Icc.2 h.le) h

theorem mass_arctan_strictMono (n : ℕ) : StrictMono fun r => mass n (Real.arctan r) :=
  fun x y h => mass_strictMonoOn_symm n (Ioo_subset_Icc_self (Real.arctan_mem_Ioo x))
    (Ioo_subset_Icc_self (Real.arctan_mem_Ioo y)) (Real.arctan_strictMono h)

/-! ### The one-sided 95% equation

For a density symmetric about zero, `F x = 19 / 20` says that the integral over `[0, x]` is `9 / 10`
of the integral over `[0, ∞)`. -/

/-- `10 I(arctan (x / √ν)) = 9 I(π / 2)` for `n = ν - 1`. -/
def IsQuantile95 (df : ℕ) (x : ℝ) : Prop :=
  10 * mass (df - 1) (Real.arctan (x / √df)) = 9 * mass (df - 1) (Real.pi / 2)

theorem scaled_strictMono {df : ℕ} (hdf : 0 < df) :
    StrictMono fun x : ℝ => mass (df - 1) (Real.arctan (x / √df)) := fun _ _ h =>
  mass_arctan_strictMono _ (div_lt_div_of_pos_right h (Real.sqrt_pos.2 (Nat.cast_pos.2 hdf)))

theorem existsUnique_quantile95 {df : ℕ} (hdf : 0 < df) :
    ∃! x : ℝ, 0 < x ∧
      10 * mass (df - 1) (Real.arctan (x / √df)) = 9 * mass (df - 1) (Real.pi / 2) := by
  have hr : 0 < √(df : ℝ) := Real.sqrt_pos.2 (Nat.cast_pos.2 hdf)
  have hπ : (0 : ℝ) < Real.pi / 2 := by linarith [Real.pi_pos]
  have hM := mass_pi_div_two_pos (df - 1)
  have hmem : 9 / 10 * mass (df - 1) (Real.pi / 2) ∈
      Ioo (mass (df - 1) 0) (mass (df - 1) (Real.pi / 2)) := by
    rw [mass_zero_right]; constructor <;> linarith
  obtain ⟨θ, hθ, he⟩ := intermediate_value_Ioo hπ.le (continuous_mass (df - 1)).continuousOn hmem
  refine ⟨√df * Real.tan θ, ⟨mul_pos hr (Real.tan_pos_of_pos_of_lt_pi_div_two hθ.1 hθ.2), ?_⟩, ?_⟩
  · rw [mul_div_cancel_left₀ _ hr.ne', Real.arctan_tan (by linarith [hθ.1]) hθ.2, he]
    ring
  · rintro y ⟨-, hy⟩
    refine (scaled_strictMono hdf).injective ?_
    rw [mul_div_cancel_left₀ _ hr.ne', Real.arctan_tan (by linarith [hθ.1]) hθ.2, he]
    linarith

/-- An upper bound on the left side below the target puts `x` strictly below the quantile. -/
theorem lt_quantile95_iff {df : ℕ} (hdf : 0 < df) {q x : ℝ} (hq : IsQuantile95 df q) :
    x < q ↔ 10 * mass (df - 1) (Real.arctan (x / √df)) < 9 * mass (df - 1) (Real.pi / 2) := by
  rw [← (scaled_strictMono hdf).lt_iff_lt, ← hq]
  constructor <;> intro h <;> linarith

theorem quantile95_lt_iff {df : ℕ} (hdf : 0 < df) {q x : ℝ} (hq : IsQuantile95 df q) :
    q < x ↔ 9 * mass (df - 1) (Real.pi / 2) < 10 * mass (df - 1) (Real.arctan (x / √df)) := by
  rw [← (scaled_strictMono hdf).lt_iff_lt, ← hq]
  constructor <;> intro h <;> linarith

/-! ### The Student t density -/

/-- The unnormalized Student t density `(1 + x² / ν) ^ (-(ν + 1) / 2)`. -/
noncomputable def kernel (df : ℕ) (x : ℝ) : ℝ := (1 + x ^ 2 / df) ^ (-((df : ℝ) + 1) / 2)

theorem kernel_base_pos (df : ℕ) (x : ℝ) : 0 < 1 + x ^ 2 / (df : ℝ) := by positivity

theorem kernel_pos (df : ℕ) (x : ℝ) : 0 < kernel df x := Real.rpow_pos_of_pos (kernel_base_pos df x) _

theorem kernel_neg (df : ℕ) (x : ℝ) : kernel df (-x) = kernel df x := by simp [kernel]

theorem continuous_kernel (df : ℕ) : Continuous (kernel df) :=
  Continuous.rpow_const (by fun_prop) fun x => Or.inl (kernel_base_pos df x).ne'

theorem kernel_eq_cos {df : ℕ} (x : ℝ) :
    kernel df x = Real.cos (Real.arctan (x / √df)) ^ (df + 1) := by
  have hb := kernel_base_pos df x
  rw [Real.cos_arctan, div_pow x, Real.sq_sqrt (Nat.cast_nonneg df), one_div, inv_pow, kernel,
    neg_div, Real.rpow_neg hb.le, Real.sqrt_eq_rpow, ← Real.rpow_mul_natCast hb.le]
  congr 2
  push_cast
  ring

/-- The substitution `x = √ν tan θ`, in derivative form. -/
theorem hasDerivAt_scaled {df : ℕ} (hdf : 0 < df) (x : ℝ) :
    HasDerivAt (fun x : ℝ => √df * mass (df - 1) (Real.arctan (x / √df))) (kernel df x) x := by
  have hr : √(df : ℝ) ≠ 0 := (Real.sqrt_pos.2 (Nat.cast_pos.2 hdf)).ne'
  have h := ((hasDerivAt_mass (df - 1) _).comp x
    ((Real.hasDerivAt_arctan (x / √df)).comp x ((hasDerivAt_id x).div_const √df))).const_mul √df
  refine h.congr_deriv ?_
  rw [kernel_eq_cos, show df + 1 = df - 1 + 2 by lia, pow_add, Real.cos_sq_arctan]
  simp only [Function.comp_apply, id_eq]
  field_simp

/-- The substitution `x = √ν tan θ`, in integral form. -/
theorem integral_kernel {df : ℕ} (hdf : 0 < df) (a b : ℝ) :
    ∫ t in a..b, kernel df t =
      √df * mass (df - 1) (Real.arctan (b / √df)) - √df * mass (df - 1) (Real.arctan (a / √df)) :=
  intervalIntegral.integral_eq_sub_of_hasDerivAt (fun x _ => hasDerivAt_scaled hdf x)
    ((continuous_kernel df).intervalIntegrable a b)

theorem integral_kernel_zero {df : ℕ} (hdf : 0 < df) (x : ℝ) :
    ∫ t in (0 : ℝ)..x, kernel df t = √df * mass (df - 1) (Real.arctan (x / √df)) := by
  simp [integral_kernel hdf]

/-- The half-line integral of the kernel is `√ν I(π / 2)`. -/
theorem tendsto_integral_kernel {df : ℕ} (hdf : 0 < df) :
    Tendsto (fun x : ℝ => ∫ t in (0 : ℝ)..x, kernel df t) atTop
      (𝓝 (√df * mass (df - 1) (Real.pi / 2))) := by
  simp_rw [integral_kernel_zero hdf]
  have hr : 0 < √(df : ℝ) := Real.sqrt_pos.2 (Nat.cast_pos.2 hdf)
  exact (((continuous_mass _).tendsto _).comp ((Real.tendsto_arctan_atTop.mono_right
    nhdsWithin_le_nhds).comp (tendsto_id.atTop_div_const hr))).const_mul _

end Student
