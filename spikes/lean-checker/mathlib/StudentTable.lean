import Quantile
import StudentBounds

/-!
# Every interval in `Spike.Linear.quantile` strictly brackets its Student t quantile

`table_checked` runs the interval test on all 40 endpoints in the kernel. The other theorems apply
to whatever `quantile df = some b` returns, so a changed table is checked again when this file
compiles.
-/

namespace Student

open Spike.Linear (quantile)

/-- Every row passes the interval test. -/
theorem table_checked :
    ∀ df < 21, (quantile df).all (fun b => brackets95 df b.lo b.hi) = true := by
  decide +kernel

theorem quantile_isSome_iff (df : ℕ) : (quantile df).isSome ↔ 1 ≤ df ∧ df ≤ 20 := by
  obtain small | large := Nat.lt_or_ge df 21
  · revert df
    decide +kernel
  · obtain ⟨n, rfl⟩ := Nat.exists_eq_add_of_le' large
    simp [show quantile (n + 21) = none from rfl]

theorem quantile_brackets95 {df : ℕ} {b : Spike.Interval} (h : quantile df = some b) :
    brackets95 df b.lo b.hi = true := by
  have range := (quantile_isSome_iff df).1 (by simp [h])
  simpa [h] using table_checked df (by lia)

/-- For every table row, exactly one real `q` satisfies `cdf df q = 19 / 20`, and it lies strictly
between the endpoints. -/
theorem quantile_sound {df : ℕ} {b : Spike.Interval} (h : quantile df = some b) :
    ∃ q ∈ Set.Ioo (b.lo : ℝ) b.hi, ∀ y, cdf df y = 19 / 20 ↔ y = q :=
  brackets95_sound (quantile_brackets95 h)

theorem cdf_quantile {df : ℕ} {b : Spike.Interval} (h : quantile df = some b) :
    cdf df b.lo < 19 / 20 ∧ 19 / 20 < cdf df b.hi :=
  cdf_of_brackets95 (quantile_brackets95 h)

end Student
