import StudentIntegral

/-!
# The Student t cumulative distribution function

`cdf df x` is the Lebesgue integral of the Student t kernel over `(-∞, x]` divided by its integral
over `ℝ`. This file proves that the kernel is integrable and evaluates both integrals, so that
`cdf df x = 19 / 20` is the equation solved in `StudentIntegral`.
-/

open Set Filter Topology MeasureTheory

namespace Student

theorem mass_neg (n : ℕ) (θ : ℝ) : mass n (-θ) = -mass n θ := by
  have h := intervalIntegral.integral_comp_neg (a := 0) (b := θ) fun a => Real.cos a ^ n
  simp only [Real.cos_neg, neg_zero] at h
  rw [mass, mass, h, ← intervalIntegral.integral_symm]

theorem abs_mass_arctan_le (n : ℕ) (r : ℝ) :
    |mass n (Real.arctan r)| ≤ mass n (Real.pi / 2) := by
  have hr := Ioo_subset_Icc_self (Real.arctan_mem_Ioo r)
  have hπ : -(Real.pi / 2) ≤ Real.pi / 2 := by linarith [Real.pi_pos]
  have hm := (mass_strictMonoOn_symm n).monotoneOn
  rw [abs_le, ← mass_neg]
  exact ⟨hm (left_mem_Icc.2 hπ) hr hr.1, hm hr (right_mem_Icc.2 hπ) hr.2⟩

theorem integral_kernel_le {df : ℕ} (hdf : 0 < df) (a b : ℝ) :
    ∫ t in a..b, kernel df t ≤ 2 * (√df * mass (df - 1) (Real.pi / 2)) := by
  rw [integral_kernel hdf, ← mul_sub, mul_left_comm]
  refine mul_le_mul_of_nonneg_left ?_ (Real.sqrt_nonneg _)
  linarith [(abs_le.1 (abs_mass_arctan_le (df - 1) (b / √df))).2,
    (abs_le.1 (abs_mass_arctan_le (df - 1) (a / √df))).1]

theorem iUnion_Ioc_neg_nat : ⋃ n : ℕ, Ioc (-(n : ℝ)) n = univ := by
  refine eq_univ_of_forall fun x => mem_iUnion.2 ?_
  obtain ⟨n, hn⟩ := exists_nat_gt |x|
  exact ⟨n, (abs_lt.1 hn).1, (abs_lt.1 hn).2.le⟩

theorem monotone_Ioc_neg_nat : Monotone fun n : ℕ => Ioc (-(n : ℝ)) n := fun _ _ h =>
  Ioc_subset_Ioc (neg_le_neg (Nat.cast_le.2 h)) (Nat.cast_le.2 h)

theorem integrable_kernel {df : ℕ} (hdf : 0 < df) : Integrable (kernel df) := by
  have hpos (μ : Measure ℝ) : 0 ≤ᵐ[μ] kernel df := ae_of_all _ fun x => (kernel_pos df x).le
  refine ⟨(continuous_kernel df).aestronglyMeasurable, ?_⟩
  rw [hasFiniteIntegral_iff_ofReal (hpos _), ← setLIntegral_univ, ← iUnion_Ioc_neg_nat,
    setLIntegral_iUnion_of_directed _ monotone_Ioc_neg_nat.directed_le]
  refine (iSup_le fun n => ?_).trans_lt
    (ENNReal.ofReal_lt_top (r := 2 * (√df * mass (df - 1) (Real.pi / 2))))
  have hn : -(n : ℝ) ≤ n := neg_le_self (Nat.cast_nonneg n)
  rw [← ofReal_integral_eq_lintegral_ofReal (continuous_kernel df).integrableOn_Ioc (hpos _),
    ← intervalIntegral.integral_of_le hn]
  exact ENNReal.ofReal_le_ofReal (integral_kernel_le hdf _ _)

theorem tendsto_mass_atTop {df : ℕ} (hdf : 0 < df) :
    Tendsto (fun x : ℝ => √df * mass (df - 1) (Real.arctan (x / √df))) atTop
      (𝓝 (√df * mass (df - 1) (Real.pi / 2))) := by
  simpa only [integral_kernel_zero hdf] using tendsto_integral_kernel hdf

theorem scaled_neg (df : ℕ) (x : ℝ) :
    √df * mass (df - 1) (Real.arctan (-x / √df)) =
      -(√df * mass (df - 1) (Real.arctan (x / √df))) := by
  rw [neg_div, Real.arctan_neg, mass_neg, mul_neg]

/-- The normalizing integral over `ℝ`. -/
theorem integral_univ_kernel {df : ℕ} (hdf : 0 < df) :
    ∫ t, kernel df t = 2 * (√df * mass (df - 1) (Real.pi / 2)) := by
  have h := tendsto_setIntegral_of_monotone (μ := volume) (f := kernel df)
    (fun n : ℕ => measurableSet_Ioc) monotone_Ioc_neg_nat (integrable_kernel hdf).integrableOn
  rw [iUnion_Ioc_neg_nat, setIntegral_univ] at h
  refine tendsto_nhds_unique h ?_
  have ht := ((tendsto_mass_atTop hdf).comp tendsto_natCast_atTop_atTop).const_mul 2
  refine ht.congr fun n => ?_
  rw [← intervalIntegral.integral_of_le (neg_le_self (Nat.cast_nonneg n)), integral_kernel hdf,
    scaled_neg, Function.comp_apply]
  ring

theorem integral_Iic_kernel {df : ℕ} (hdf : 0 < df) (x : ℝ) :
    ∫ t in Iic x, kernel df t =
      √df * mass (df - 1) (Real.arctan (x / √df)) + √df * mass (df - 1) (Real.pi / 2) := by
  have hU : ⋃ n : ℕ, Ioc (x - n) x = Iic x := by
    ext y
    simp only [mem_iUnion, mem_Ioc, mem_Iic]
    refine ⟨fun ⟨_, h⟩ => h.2, fun h => ?_⟩
    obtain ⟨n, hn⟩ := exists_nat_gt (x - y)
    exact ⟨n, by linarith, h⟩
  have hm : Monotone fun n : ℕ => Ioc (x - n) x := fun _ _ h =>
    Ioc_subset_Ioc_left (sub_le_sub_left (Nat.cast_le.2 h) x)
  have h := tendsto_setIntegral_of_monotone (μ := volume) (f := kernel df)
    (fun n : ℕ => measurableSet_Ioc) hm (integrable_kernel hdf).integrableOn
  rw [hU] at h
  refine tendsto_nhds_unique h ?_
  have ha : Tendsto (fun n : ℕ => (n : ℝ) - x) atTop atTop :=
    tendsto_atTop_add_const_right _ (-x) tendsto_natCast_atTop_atTop
  refine (((tendsto_mass_atTop hdf).comp ha).const_add
    (√df * mass (df - 1) (Real.arctan (x / √df)))).congr fun n => ?_
  rw [← intervalIntegral.integral_of_le (sub_le_self x (Nat.cast_nonneg n)), integral_kernel hdf,
    ← neg_sub (n : ℝ) x, scaled_neg, Function.comp_apply]
  ring

/-- The Student t cumulative distribution function with `df` degrees of freedom. -/
noncomputable def cdf (df : ℕ) (x : ℝ) : ℝ := (∫ t in Iic x, kernel df t) / ∫ t, kernel df t

/-- `cdf` is the distribution function of `C * kernel` for every `C` that gives total mass one. -/
theorem integral_Iic_of_normalized {df : ℕ} {C : ℝ} (hC : ∫ t, C * kernel df t = 1) (x : ℝ) :
    ∫ t in Iic x, C * kernel df t = cdf df x := by
  rw [integral_const_mul] at hC ⊢
  rw [cdf, eq_div_iff (right_ne_zero_of_mul_eq_one hC), mul_right_comm, hC, one_mul]

/-- The formula evaluated by `check_quantiles.py`. -/
theorem cdf_eq {df : ℕ} (hdf : 0 < df) (x : ℝ) :
    cdf df x =
      (1 + mass (df - 1) (Real.arctan (x / √df)) / mass (df - 1) (Real.pi / 2)) / 2 := by
  have hr : √(df : ℝ) ≠ 0 := (Real.sqrt_pos.2 (Nat.cast_pos.2 hdf)).ne'
  have hM := (mass_pi_div_two_pos (df - 1)).ne'
  rw [cdf, integral_Iic_kernel hdf, integral_univ_kernel hdf]
  field_simp
  ring

theorem cdf_strictMono {df : ℕ} (hdf : 0 < df) : StrictMono (cdf df) := fun x y h => by
  rw [cdf_eq hdf, cdf_eq hdf]
  have := div_lt_div_of_pos_right (scaled_strictMono hdf h) (mass_pi_div_two_pos (df - 1))
  linarith

theorem cdf_eq_iff {df : ℕ} (hdf : 0 < df) (x : ℝ) : cdf df x = 19 / 20 ↔ IsQuantile95 df x := by
  have hM := mass_pi_div_two_pos (df - 1)
  rw [cdf_eq hdf, IsQuantile95, div_eq_iff two_ne_zero, ← eq_sub_iff_add_eq', div_eq_iff hM.ne']
  constructor <;> intro h <;> linarith

/-- The 95th percentile exists, is unique among all reals, and is positive. -/
theorem existsUnique_cdf {df : ℕ} (hdf : 0 < df) : ∃! x : ℝ, cdf df x = 19 / 20 := by
  obtain ⟨q, ⟨-, hq⟩, -⟩ := existsUnique_quantile95 hdf
  have h := (cdf_eq_iff hdf q).2 hq
  exact ⟨q, h, fun y hy => (cdf_strictMono hdf).injective (hy.trans h.symm)⟩

theorem pos_of_cdf_eq {df : ℕ} (hdf : 0 < df) {q : ℝ} (hq : cdf df q = 19 / 20) : 0 < q := by
  refine (cdf_strictMono hdf).lt_iff_lt.1 ?_
  rw [hq, cdf_eq hdf]
  norm_num

/-- Certifying `lo < q < hi` reduces to one strict comparison of integrals at each endpoint. -/
theorem quantile_mem_Ioo_iff {df : ℕ} (hdf : 0 < df) {q lo hi : ℝ} (hq : cdf df q = 19 / 20) :
    q ∈ Ioo lo hi ↔
      10 * mass (df - 1) (Real.arctan (lo / √df)) < 9 * mass (df - 1) (Real.pi / 2) ∧
        9 * mass (df - 1) (Real.pi / 2) < 10 * mass (df - 1) (Real.arctan (hi / √df)) := by
  have h := (cdf_eq_iff hdf q).1 hq
  rw [mem_Ioo, lt_quantile95_iff hdf h, quantile95_lt_iff hdf h]

/-- `quantile_mem_Ioo_iff` in terms of the recurrence, for endpoints that are not negative. -/
theorem quantile_mem_Ioo_iff_integral {df : ℕ} (hdf : 0 < df) {q lo hi : ℝ}
    (hq : cdf df q = 19 / 20) (hlo : 0 ≤ lo) (hhi : 0 ≤ hi) :
    q ∈ Ioo lo hi ↔
      10 * integral (Real.arctan (lo / √df)) √(lo ^ 2 / (df + lo ^ 2)) √(df / (df + lo ^ 2))
          (df - 1) < 9 * integral (Real.pi / 2) 1 0 (df - 1) ∧
        9 * integral (Real.pi / 2) 1 0 (df - 1) <
          10 * integral (Real.arctan (hi / √df)) √(hi ^ 2 / (df + hi ^ 2)) √(df / (df + hi ^ 2))
            (df - 1) := by
  rw [quantile_mem_Ioo_iff hdf hq, mass_arctan_scaled _ hdf hlo, mass_arctan_scaled _ hdf hhi,
    mass_pi_div_two]

end Student
