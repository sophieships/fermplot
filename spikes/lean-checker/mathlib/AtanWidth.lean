import AtanBounds
import Mathlib.Tactic.NormNum

/-! # The arctangent bounds are within `10⁻¹⁹` of each other at every positive rational -/

namespace Student

theorem lt_gridDown (x : ℚ) : x - 1 / 10 ^ 24 < gridDown x := by
  have h : x * 10 ^ 24 < (x * 10 ^ 24).floor + 1 := by exact_mod_cast Rat.lt_floor_add_one _
  rw [gridDown, lt_div_iff₀ (by positivity), sub_mul, one_div_mul_cancel (by positivity)]
  linarith

theorem gridUp_lt (x : ℚ) : gridUp x < x + 1 / 10 ^ 24 := by
  have := lt_gridDown (-x)
  rw [gridUp]
  linarith

theorem arctan_sub_le {a b : ℝ} (h : a ≤ b) : Real.arctan b - Real.arctan a ≤ b - a := by
  have slope (x : ℝ) : HasDerivAt (fun x => x - Real.arctan x) (1 - 1 / (1 + x ^ 2)) x :=
    (hasDerivAt_id' x).sub (Real.hasDerivAt_arctan x)
  have mono : Monotone fun x : ℝ => x - Real.arctan x :=
    monotone_of_deriv_nonneg (fun x => (slope x).differentiableAt) fun x => by
      rw [(slope x).deriv, sub_nonneg]
      exact (div_le_one (by positivity)).2 (by nlinarith [sq_nonneg x])
  have := mono h
  simp only at this
  linarith

theorem atanSum_succ (v : ℚ) : (atanSum 25 v : ℝ) = atanSum 24 v + (v : ℝ) ^ 49 / 49 := by
  rw [atanSum_cast, atanSum_cast, Finset.sum_range_succ]
  norm_num

theorem pow_49_le {v : ℚ} (h0 : 0 ≤ v) (h1 : v ≤ 4143 / 10000) :
    (v : ℝ) ^ 49 / 49 ≤ 1 / 10 ^ 20 := by
  have : (v : ℝ) ≤ (4143 / 10000 : ℚ) := Rat.cast_le.2 h1
  have := pow_le_pow_left₀ (by exact_mod_cast h0) this 49
  norm_num at this ⊢
  linarith

theorem atanSum_gridUp_le {v : ℚ} (h0 : 0 ≤ v) (h1 : v ≤ 29 / 70) :
    (atanSum 25 (gridUp v) : ℝ) ≤ Real.arctan v + 1 / 10 ^ 20 + 1 / 10 ^ 24 := by
  have up := le_gridUp v
  have near := gridUp_lt v
  have even := atanSum_even_le 12 (h0.trans up)
  have tail := pow_49_le (h0.trans up) (by norm_num at near; linarith)
  have slope := arctan_sub_le ((Rat.cast_le (K := ℝ)).2 up)
  have near' := (Rat.cast_lt (K := ℝ)).2 near
  rw [atanSum_succ]
  push_cast at *
  linarith

theorem le_atanSum_gridDown {v : ℚ} (h0 : 0 ≤ v) (h1 : v ≤ 29 / 70) :
    Real.arctan v ≤ (atanSum 24 (gridDown v) : ℝ) + 1 / 10 ^ 20 + 1 / 10 ^ 24 := by
  have down := gridDown_le v
  have near := lt_gridDown v
  have odd := le_atanSum_odd 12 (gridDown_nonneg h0)
  have tail := pow_49_le (gridDown_nonneg h0) (by linarith)
  have slope := arctan_sub_le ((Rat.cast_le (K := ℝ)).2 down)
  have near' := (Rat.cast_lt (K := ℝ)).2 near
  rw [atanSum_succ] at odd
  push_cast at *
  linarith

theorem piHi_sub_piLo : (piHi : ℝ) - piLo = 1 / 10 ^ 20 := by
  norm_num [piHi, piLo]

theorem reduced_le {y : ℚ} (h0 : 0 < y) (h1 : ¬y ≤ 29 / 70) : (1 - y) / (1 + y) ≤ 29 / 70 := by
  rw [div_le_iff₀ (by linarith)]
  linarith

theorem atanUnit_width {y : ℚ} (h0 : 0 < y) (h1 : y ≤ 1) :
    (atanUnitHi y : ℝ) - atanUnitLo y ≤ 9 / 4 / 10 ^ 20 + 2 / 10 ^ 24 := by
  rw [atanUnitHi, atanUnitLo]
  split
  · have := atanSum_gridUp_le h0.le ‹_›
    have := le_atanSum_gridDown h0.le ‹_›
    linarith
  · have := atanSum_gridUp_le (reduced_nonneg h0 h1) (reduced_le h0 ‹_›)
    have := le_atanSum_gridDown (reduced_nonneg h0 h1) (reduced_le h0 ‹_›)
    have := piHi_sub_piLo
    push_cast at *
    linarith

theorem atan_width (x : ℚ) (hx : 0 < x) : atanHi x - atanLo x ≤ 1 / 10 ^ 19 := by
  rw [← Rat.cast_le (K := ℝ)]
  have pis := piHi_sub_piLo
  rw [atanHi, atanLo]
  split
  · have unit := atanUnit_width hx ‹_›
    have hi := (Rat.cast_lt (K := ℝ)).2 (gridUp_lt (atanUnitHi x))
    have lo := (Rat.cast_lt (K := ℝ)).2 (lt_gridDown (atanUnitLo x))
    push_cast at *
    linarith
  · have unit := atanUnit_width (inv_pos.2 hx) (inv_le_one_of_one_le₀ (not_le.1 ‹_›).le)
    have hi := (Rat.cast_lt (K := ℝ)).2 (gridUp_lt (piHi / 2 - atanUnitLo x⁻¹))
    have lo := (Rat.cast_lt (K := ℝ)).2 (lt_gridDown (piLo / 2 - atanUnitHi x⁻¹))
    push_cast at *
    linarith

end Student
