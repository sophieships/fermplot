import StudentCdf

/-! Closed-form values that pin the definitions, and the axioms each main theorem uses. -/

open Set MeasureTheory

namespace Student

example : kernel 1 1 = 1 / 2 := by norm_num [kernel, Real.rpow_neg_one]

/-- One degree of freedom is the Cauchy density, whose normalizer is `π`. -/
example : ∫ t, kernel 1 t = Real.pi := by
  rw [integral_univ_kernel one_pos, mass_pi_div_two]
  simp [integral]
  ring

/-- The upper quartile of the Cauchy distribution is 1. -/
example : cdf 1 1 = 3 / 4 := by
  rw [cdf_eq one_pos, mass_pi_div_two, mass_eq]
  simp only [integral, Nat.cast_one, Real.sqrt_one, div_one, Real.arctan_one, Nat.sub_self]
  field_simp
  norm_num

/-- With two degrees of freedom the normalizer is `2 √2`. -/
example : ∫ t, kernel 2 t = 2 * √2 := by
  rw [integral_univ_kernel two_pos, mass_pi_div_two]
  norm_num [integral]

/-- With three degrees of freedom the normalizer is `√3 π / 2`. -/
example : ∫ t, kernel 3 t = √3 * Real.pi / 2 := by
  rw [integral_univ_kernel three_pos, mass_pi_div_two]
  norm_num [integral]
  ring

/-- `√(162 / 19)`, or 2.9199856, is the 95th percentile with two degrees of freedom. -/
example : cdf 2 √(162 / 19) = 19 / 20 := by
  have h : √((162 / 19 : ℝ) / ((2 : ℕ) + 162 / 19)) = 9 / 10 := by
    rw [Real.sqrt_eq_iff_mul_self_eq_of_pos] <;> norm_num
  rw [cdf_eq two_pos, mass_pi_div_two, mass_arctan_scaled _ two_pos (Real.sqrt_nonneg _),
    Real.sq_sqrt (by norm_num), h]
  norm_num [integral]

end Student

#print axioms Student.mass_eq
#print axioms Student.mass_strictMonoOn
#print axioms Student.mass_pi_div_two_pos
#print axioms Student.existsUnique_quantile95
#print axioms Student.integral_kernel
#print axioms Student.integrable_kernel
#print axioms Student.integral_Iic_of_normalized
#print axioms Student.cdf_eq
#print axioms Student.existsUnique_cdf
#print axioms Student.quantile_mem_Ioo_iff_integral
