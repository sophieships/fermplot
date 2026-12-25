import Scaling

/-! Controls for `Scaling`: hand-computed conversions, premises that cannot be dropped, one
design taken from binary64 entries to its bound, and the axioms used. -/

namespace Planner.ScalingTests

open Matrix Planner Spike.Linear

/-! ### Conversion -/

#guard commonScale !![(1 / 2 : ℚ), 3; 1 / 8, -5 / 4] = 8
#guard integerRows !![(1 / 2 : ℚ), 3; 1 / 8, -5 / 4] = !![4, 24; 1, -10]
#guard commonScale !![(1 : ℚ), -2; 0, 7] = 1

/-- Without power-of-two denominators the largest denominator is not a common one. -/
theorem dyadic_needed : ¬ ∀ i j, (integerRows !![(1 / 2 : ℚ), 1 / 3] i j : ℚ) =
    commonScale !![(1 / 2 : ℚ), 1 / 3] * !![(1 / 2 : ℚ), 1 / 3] i j := by decide +kernel

/-! ### Row layout: existing 0 1, added 2 3 4, centers 5 -/

#guard (fixedRows (e := 2) (k := 3) (c := 1) !![0; 1; 2; 3; 4; 5]).submatrix finSumFinEquiv.symm id
  = !![0; 1; 5]
#guard ∀ i : Fin 3, layout (e := 2) (c := 1) (addedRow i) = .inr i
#guard ∀ i : Fin 6, layout.symm (layout (e := 2) (k := 3) (c := 1) i) = i

/-! ### Premises and steps that matter -/

/-- Added rows off the pool: `2 / (2 * (1/2 + 1/8)) = 8/5`, so `r ≤ 1` needs `hpick`. -/
theorem pool_rows_needed : productionFraction (e := 0) (k := 2) (c := 0)
    !![1, -1; 1, 1] !![1, -1 / 2; 1, 1 / 2] = some (8 / 5) := by decide +kernel

/-- The stacked matrix gives scale 2 to both parts and the fraction 1. -/
theorem stacked_scale : productionFraction (e := 0) (k := 2) (c := 0)
    !![1, -1; 1, 1] !![1, -1; 1, 1; 1, 1 / 2] = some 1 := by decide +kernel

/-- Converting design and pool separately doubles only the pool rows and gives 1/4. -/
theorem separate_scales : dFraction (integerRows !![(1 : ℚ), -1; 1, 1])
    (0 : Matrix (Fin 0) (Fin 2) ℤ) (integerRows !![(1 : ℚ), -1; 1, 1; 1, 1 / 2]) 2 =
    some (1 / 4) := by decide +kernel

/-- Repeated rows leave the slope inestimable, and elimination rejects the design. -/
theorem singular_rejected : productionFraction (e := 0) (k := 2) (c := 0)
    !![1, 1 / 2; 1, 1 / 2] !![1, -1 / 2; 1, 1 / 2] = none := by decide +kernel

/-! ### Fractions recorded from `certificates.efficiency` -/

/-- One existing run, three added, one center, on the binary64 values of 0.1, 0.7 and -0.3. -/
theorem recorded_tenths : productionFraction (e := 1) (k := 3) (c := 1)
    !![1, 3602879701896397 / 36028797018963968; 1, -1; 1, 3152519739159347 / 4503599627370496;
      1, 3152519739159347 / 4503599627370496; 1, 0]
    !![1, -1; 1, -5404319552844595 / 18014398509481984; 1, 3152519739159347 / 4503599627370496;
      1, 1] =
    some (3147829970486739076858387708562641 / 4527033823535052660282481243167133) := by
  decide +kernel

theorem recorded_two_factors : productionFraction (e := 1) (k := 3) (c := 1)
    !![1, 1 / 2, -1 / 4; 1, -1, 1; 1, 1, 1; 1, 1, -1; 1, 0, 0]
    !![1, -1, -1; 1, -1, 1; 1, 1, -1; 1, 1, 1] = some (515 / 1211) := by decide +kernel

/-! ### One design from binary64 entries to its bound -/

/-- One existing run at the center, two added runs, one reserved center. -/
def design : Matrix (Fin (1 + 2 + 1)) (Fin 2) ℚ := !![1, 0; 1, -1 / 2; 1, 1 / 2; 1, 0]

def pool : Matrix (Fin 2) (Fin 2) ℚ := !![1, 1 / 2; 1, -1 / 2]

theorem finite64_half (m : ℤ) (h : m.natAbs < 2 ^ 53) : Finite64 (m / 2) :=
  ⟨m, -1, h, by decide, by decide, (div_eq_mul_inv _ _).trans
    (congrArg ((m : ℚ) * ·) (by decide +kernel))⟩

theorem design_finite (i j) : Finite64 (design i j) := by
  have h : design = (!![2, 0; 2, -1; 2, 1; 2, 0] : Matrix (Fin 4) (Fin 2) ℤ).map
      fun m ↦ (m : ℚ) / 2 := by decide +kernel
  rw [h]
  exact finite64_half _ (by revert i j; decide +kernel)

theorem pool_finite (i j) : Finite64 (pool i j) := by
  have h : pool = (!![2, 1; 2, -1] : Matrix (Fin 2) (Fin 2) ℤ).map fun m ↦ (m : ℚ) / 2 := by
    decide +kernel
  rw [h]
  exact finite64_half _ (by revert i j; decide +kernel)

/-- The added runs are pool rows 1 and 0, in that order. -/
theorem added_from_pool (i : Fin 2) : ∃ x, design (addedRow i) = pool x :=
  have h : design.submatrix addedRow id = pool.submatrix Fin.rev id := by decide +kernel
  ⟨i.rev, congrFun h i⟩

theorem fraction_eq : productionFraction design pool = some 1 := by decide +kernel

theorem down_one : Down 1 1 := by
  have habs (x : ℚ) : x.abs = |x| := by
    rcases le_total 0 x with h | h
    · rw [Rat.abs_of_nonneg h, abs_of_nonneg h]
    · rw [Rat.abs_of_nonpos h, abs_of_nonpos h]
  refine ⟨1, ⟨⟨1, 0, by decide, by decide, by decide, by decide +kernel⟩, fun z _ ↦ ?_,
    fun z _ hz h ↦ absurd ?_ hz⟩, by simp⟩
  · rw [habs, habs, sub_self, abs_zero]
    exact abs_nonneg _
  · rw [habs, habs, sub_self, abs_zero, abs_eq_zero, sub_eq_zero] at h
    exact h.symm

/-- Every premise of `production_bound` holds here, so this design is D-optimal. -/
theorem design_optimal (w : Fin 2 → ℝ) (hw : ∀ i, 0 ≤ w i) (hk : ∑ i, w i ≤ 2)
    (hrank : 0 < (competitor (information (fixedRows design)) (pool.map Rat.cast) w).det) :
    1 ≤ dEfficiency (information design)
      (competitor (information (fixedRows design)) (pool.map Rat.cast) w) := by
  have h := (production_bound design_finite pool_finite added_from_pool fraction_eq
    down_one).2.2 w hw (by exact_mod_cast hk) hrank
  exact_mod_cast h

/-! ### Axioms -/

/-- info: 'Planner.isDyadic_of_finite64' depends on axioms: [propext, Classical.choice, Quot.sound] -/
#guard_msgs in #print axioms isDyadic_of_finite64
/-- info: 'Planner.real_integerRows' depends on axioms: [propext, Classical.choice, Quot.sound] -/
#guard_msgs in #print axioms real_integerRows
/-- info: 'Planner.production_bound' depends on axioms: [propext, Classical.choice, Quot.sound] -/
#guard_msgs in #print axioms production_bound
/-- info: 'Planner.ScalingTests.design_optimal' depends on axioms: [propext, Classical.choice, Quot.sound] -/
#guard_msgs in #print axioms design_optimal

end Planner.ScalingTests
