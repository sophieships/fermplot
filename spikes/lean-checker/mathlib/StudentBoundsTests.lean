import StudentTable

/-! # Controls for the interval test, and the axioms each main theorem uses -/

namespace Student

open Spike.Linear (quantile)

example : sqrtDown 2 = 1414213562373095048801688 / 10 ^ 24 := by decide +kernel
example : sqrtUp 2 = 1414213562373095048801689 / 10 ^ 24 := by decide +kernel
example : sqrtDown (9 / 4) = 3 / 2 := by decide +kernel

/-- The test accepts an interval that is not a table row, and one with unequal denominators. -/
example : brackets95 5 2 (21 / 10) = true := by decide +kernel
example : brackets95 1 (631 / 100) (19 / 3) = true := by decide +kernel

/-- Each one-sided test rejects the opposite endpoint of every row. -/
example : ∀ df < 21, (quantile df).all (fun b =>
    !belowQuantile95 df b.hi && !aboveQuantile95 df b.lo) = true := by decide +kernel

/-- Every row shifted by one width in either direction is rejected. -/
example : ∀ df < 21, (quantile df).all (fun b =>
    !brackets95 df (b.lo - 1 / 10 ^ 17) b.lo &&
      !brackets95 df b.hi (b.hi + 1 / 10 ^ 17)) = true := by decide +kernel

/-- Every row is rejected for one more degree of freedom, and for one fewer. -/
example : ∀ df < 21, (quantile df).all (fun b =>
    !brackets95 (df + 1) b.lo b.hi && !brackets95 (df - 1) b.lo b.hi) = true := by decide +kernel

/-- The two-sided 95% critical value for five degrees of freedom, 2.570581835636, is rejected. -/
example : brackets95 5 (2570581835636 / 10 ^ 12) (2570581835637 / 10 ^ 12) = false := by
  decide +kernel

/-- Reversed endpoints, zero degrees of freedom and a zero lower endpoint are rejected. -/
example : brackets95 5 (21 / 10) 2 = false := by decide +kernel
example : brackets95 0 2 3 = false := by decide +kernel
example : brackets95 5 0 3 = false := by decide +kernel

/-- An interval too narrow for the odd-df enclosures is rejected even though it holds the root. -/
example : brackets95 1 (631375151467504309896 / 10 ^ 20) (631375151467504309897 / 10 ^ 20) =
    false := by decide +kernel

/-- Rejection of the row just above the df 5 row is mathematically right: no root lies in it. -/
example : ¬∃ q ∈ Set.Ioo (2015048373334 / 10 ^ 12 : ℝ) (2015048373335 / 10 ^ 12),
    cdf 5 q = 19 / 20 := by
  rintro ⟨q, ⟨left, -⟩, hq⟩
  have := lt_of_aboveQuantile95 (df := 5) (x := 2015048373334 / 10 ^ 12) (by decide +kernel)
    ((cdf_eq_iff (by norm_num) q).1 hq)
  push_cast at this
  linarith

/-- With two degrees of freedom the certified root is the closed form `√(162 / 19)`. -/
example : (2919985580353 / 10 ^ 12 : ℝ) < √(162 / 19) ∧ √(162 / 19) < 2919985580354 / 10 ^ 12 :=
  ⟨Real.lt_sqrt_of_sq_lt (by norm_num), (Real.sqrt_lt' (by norm_num)).2 (by norm_num)⟩

end Student

#print axioms Student.table_checked
#print axioms Student.quantile_isSome_iff
#print axioms Student.quantile_sound
#print axioms Student.cdf_quantile
