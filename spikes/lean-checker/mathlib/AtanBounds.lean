import Mathlib.Analysis.Calculus.Deriv.MeanValue
import Mathlib.Analysis.SpecialFunctions.Trigonometric.ArctanDeriv
import Mathlib.Analysis.Real.Pi.Bounds
import Mathlib.Tactic.FieldSimp
import Mathlib.Tactic.Linarith
import Mathlib.Tactic.Positivity
import Mathlib.Tactic.Ring

/-!
# Executable rational bounds for `Real.arctan`

The argument is reduced to `[0, 29/70]` with `arctan x = π/2 - arctan x⁻¹` and
`arctan y = π/4 - arctan ((1 - y) / (1 + y))`, rounded outward to a grid of `10⁻²⁴`,
and passed to adjacent partial sums of the alternating arctangent series.
`29/70` is close to `√2 - 1`, the fixed point of the second reduction.
-/

namespace Student

open Finset

/-! ## Alternating sums bound `Real.arctan` on `[0, ∞)` -/

theorem alternating_geom_mul (n : ℕ) (x : ℝ) :
    (∑ i ∈ range n, (-1) ^ i * x ^ (2 * i)) * (1 + x ^ 2) = 1 - (-1) ^ n * x ^ (2 * n) := by
  induction n with
  | zero => simp
  | succ n ih => rw [sum_range_succ, add_mul, ih]; ring

theorem hasDerivAt_arctan_sub_sum (n : ℕ) (x : ℝ) :
    HasDerivAt
      (fun v => (-1) ^ n * (Real.arctan v - ∑ i ∈ range n, (-1) ^ i * v ^ (2 * i + 1) / (2 * i + 1)))
      (x ^ (2 * n) / (1 + x ^ 2)) x := by
  have term (i : ℕ) (_ : i ∈ range n) :
      HasDerivAt (fun v : ℝ => (-1) ^ i * v ^ (2 * i + 1) / (2 * i + 1))
        ((-1) ^ i * x ^ (2 * i)) x := by
    have h := ((hasDerivAt_pow (2 * i + 1) x).const_mul ((-1 : ℝ) ^ i)).div_const (2 * i + 1 : ℝ)
    convert h using 1
    have : (2 * i + 1 : ℝ) ≠ 0 := by positivity
    push_cast
    field_simp
  have h := ((Real.hasDerivAt_arctan x).sub (HasDerivAt.fun_sum term)).const_mul ((-1 : ℝ) ^ n)
  convert h using 1
  have pos : (1 + x ^ 2 : ℝ) ≠ 0 := by positivity
  have sum : ∑ i ∈ range n, (-1) ^ i * x ^ (2 * i) = (1 - (-1) ^ n * x ^ (2 * n)) / (1 + x ^ 2) :=
    (eq_div_iff pos).2 (alternating_geom_mul n x)
  have sq : ((-1 : ℝ) ^ n) * (-1) ^ n = 1 := by rw [← mul_pow]; simp
  rw [sum, ← sub_div, ← mul_div_assoc]
  congr 1
  linear_combination -x ^ (2 * n) * sq

/-- The remainder after `n` terms has the sign of the first omitted term. -/
theorem arctan_sub_sum_sign (n : ℕ) {v : ℝ} (hv : 0 ≤ v) :
    0 ≤ (-1) ^ n * (Real.arctan v - ∑ i ∈ range n, (-1) ^ i * v ^ (2 * i + 1) / (2 * i + 1)) := by
  have mono := monotoneOn_of_deriv_nonneg (convex_Ici (0 : ℝ))
    (fun x _ => (hasDerivAt_arctan_sub_sum n x).continuousAt.continuousWithinAt)
    (fun x _ => (hasDerivAt_arctan_sub_sum n x).differentiableAt.differentiableWithinAt)
    (fun x _ => by rw [(hasDerivAt_arctan_sub_sum n x).deriv, pow_mul]; positivity)
  simpa using mono Set.self_mem_Ici hv hv

/-! ## Executable definitions -/

/-- Round down to a multiple of `10⁻²⁴`. -/
def gridDown (x : ℚ) : ℚ := (x * 10 ^ 24).floor / 10 ^ 24

/-- Round up to a multiple of `10⁻²⁴`. -/
def gridUp (x : ℚ) : ℚ := -gridDown (-x)

/-- Horner form of `∑ i < n, (-s) ^ i / (2 * (k + i) + 1)`. -/
def atanHorner (s : ℚ) : ℕ → ℕ → ℚ
  | 0, _ => 0
  | n + 1, k => 1 / (2 * k + 1 : ℕ) - s * atanHorner s n (k + 1)

/-- The first `n` terms of the arctangent series at `v`. -/
def atanSum (n : ℕ) (v : ℚ) : ℚ := v * atanHorner (v * v) n 0

def piLo : ℚ := 314159265358979323846 / 10 ^ 20
def piHi : ℚ := 314159265358979323847 / 10 ^ 20

/-- Lower bound for `arctan` on `[0, 1]`. -/
def atanUnitLo (y : ℚ) : ℚ :=
  if y ≤ 29 / 70 then atanSum 24 (gridDown y)
  else piLo / 4 - atanSum 25 (gridUp ((1 - y) / (1 + y)))

/-- Upper bound for `arctan` on `[0, 1]`. -/
def atanUnitHi (y : ℚ) : ℚ :=
  if y ≤ 29 / 70 then atanSum 25 (gridUp y)
  else piHi / 4 - atanSum 24 (gridDown ((1 - y) / (1 + y)))

/-- Lower bound for `arctan` at positive rationals, a multiple of `10⁻²⁴`. -/
def atanLo (x : ℚ) : ℚ :=
  gridDown (if x ≤ 1 then atanUnitLo x else piLo / 2 - atanUnitHi x⁻¹)

/-- Upper bound for `arctan` at positive rationals, a multiple of `10⁻²⁴`. -/
def atanHi (x : ℚ) : ℚ :=
  gridUp (if x ≤ 1 then atanUnitHi x else piHi / 2 - atanUnitLo x⁻¹)

/-! ## Soundness -/

theorem gridDown_le (x : ℚ) : gridDown x ≤ x := by
  rw [gridDown, div_le_iff₀ (by positivity)]
  exact Rat.le_floor_iff.1 le_rfl

theorem le_gridUp (x : ℚ) : x ≤ gridUp x := by
  have := gridDown_le (-x)
  rw [gridUp]
  linarith

theorem gridDown_nonneg {x : ℚ} (hx : 0 ≤ x) : 0 ≤ gridDown x := by
  have : (0 : ℤ) ≤ (x * 10 ^ 24).floor := Rat.le_floor_iff.2 (by simpa using hx)
  have : (0 : ℚ) ≤ (x * 10 ^ 24).floor := by exact_mod_cast this
  rw [gridDown]
  positivity

theorem atanHorner_eq (s : ℚ) (n k : ℕ) :
    atanHorner s n k = ∑ i ∈ range n, (-s) ^ i / (2 * (k + i) + 1) := by
  induction n generalizing k with
  | zero => simp [atanHorner]
  | succ n ih =>
    rw [atanHorner, ih, sum_range_succ', mul_sum, sub_eq_add_neg, ← sum_neg_distrib, add_comm]
    congr 1
    · refine sum_congr rfl fun i _ => ?_
      push_cast
      ring
    · simp

theorem atanSum_cast (n : ℕ) (v : ℚ) :
    (atanSum n v : ℝ) = ∑ i ∈ range n, (-1) ^ i * (v : ℝ) ^ (2 * i + 1) / (2 * i + 1) := by
  rw [atanSum, atanHorner_eq, mul_sum]
  push_cast
  refine sum_congr rfl fun i _ => ?_
  rw [neg_pow]
  ring

theorem atanSum_even_le (m : ℕ) {v : ℚ} (hv : 0 ≤ v) :
    (atanSum (2 * m) v : ℝ) ≤ Real.arctan v := by
  have h := arctan_sub_sum_sign (2 * m) (v := v) (by exact_mod_cast hv)
  rw [← atanSum_cast, pow_mul] at h
  norm_num at h
  exact h

theorem le_atanSum_odd (m : ℕ) {v : ℚ} (hv : 0 ≤ v) :
    Real.arctan v ≤ (atanSum (2 * m + 1) v : ℝ) := by
  have h := arctan_sub_sum_sign (2 * m + 1) (v := v) (by exact_mod_cast hv)
  rw [← atanSum_cast, pow_succ, pow_mul] at h
  norm_num at h
  exact h

theorem atanSum_gridDown_le {v : ℚ} (hv : 0 ≤ v) :
    (atanSum 24 (gridDown v) : ℝ) ≤ Real.arctan v :=
  (atanSum_even_le 12 (gridDown_nonneg hv)).trans
    (Real.arctan_mono (by exact_mod_cast gridDown_le v))

theorem le_atanSum_gridUp {v : ℚ} (hv : 0 ≤ v) :
    Real.arctan v ≤ (atanSum 25 (gridUp v) : ℝ) :=
  (Real.arctan_mono (by exact_mod_cast le_gridUp v)).trans
    (le_atanSum_odd 12 (hv.trans (le_gridUp v)))

theorem piLo_lt : (piLo : ℝ) < Real.pi := by
  have := Real.pi_gt_d20
  norm_num [piLo] at this ⊢
  exact this

theorem lt_piHi : Real.pi < (piHi : ℝ) := by
  have := Real.pi_lt_d20
  norm_num [piHi] at this ⊢
  exact this

theorem arctan_quarter {y : ℝ} (h0 : 0 < y) :
    Real.arctan y = Real.pi / 4 - Real.arctan ((1 - y) / (1 + y)) := by
  have hy : (1 + y) ≠ 0 := by positivity
  have h : y * ((1 - y) / (1 + y)) < 1 := by
    rw [← mul_div_assoc, div_lt_one (by positivity)]
    nlinarith
  have key : (y + (1 - y) / (1 + y)) / (1 - y * ((1 - y) / (1 + y))) = 1 := by
    rw [div_eq_one_iff_eq (by linarith)]
    field_simp
    ring
  have := Real.arctan_add h
  rw [key, Real.arctan_one] at this
  linarith

theorem reduced_nonneg {y : ℚ} (h0 : 0 < y) (h1 : y ≤ 1) : 0 ≤ (1 - y) / (1 + y) :=
  div_nonneg (by linarith) (by linarith)

theorem atanUnitLo_le {y : ℚ} (h0 : 0 < y) (h1 : y ≤ 1) :
    (atanUnitLo y : ℝ) ≤ Real.arctan y := by
  rw [atanUnitLo]
  split
  · exact atanSum_gridDown_le h0.le
  · have := le_atanSum_gridUp (reduced_nonneg h0 h1)
    have := piLo_lt
    rw [arctan_quarter (by exact_mod_cast h0)]
    push_cast at *
    linarith

theorem le_atanUnitHi {y : ℚ} (h0 : 0 < y) (h1 : y ≤ 1) :
    Real.arctan y ≤ (atanUnitHi y : ℝ) := by
  rw [atanUnitHi]
  split
  · exact le_atanSum_gridUp h0.le
  · have := atanSum_gridDown_le (reduced_nonneg h0 h1)
    have := lt_piHi
    rw [arctan_quarter (by exact_mod_cast h0)]
    push_cast at *
    linarith

theorem arctan_complement {x : ℚ} (hx : 0 < x) :
    Real.arctan x = Real.pi / 2 - Real.arctan (x⁻¹ : ℚ) := by
  rw [Rat.cast_inv, Real.arctan_inv_of_pos (by exact_mod_cast hx)]
  ring

theorem atanLo_le (x : ℚ) (hx : 0 < x) : (atanLo x : ℝ) ≤ Real.arctan (x : ℝ) := by
  rw [atanLo]
  refine (Rat.cast_le.2 (gridDown_le _)).trans ?_
  split
  · exact atanUnitLo_le hx ‹_›
  · have := le_atanUnitHi (inv_pos.2 hx) (inv_le_one_of_one_le₀ (not_le.1 ‹_›).le)
    have := piLo_lt
    rw [arctan_complement hx, Rat.cast_sub, Rat.cast_div, Rat.cast_ofNat]
    linarith

theorem le_atanHi (x : ℚ) (hx : 0 < x) : Real.arctan (x : ℝ) ≤ (atanHi x : ℝ) := by
  rw [atanHi]
  refine le_trans ?_ (Rat.cast_le.2 (le_gridUp _))
  split
  · exact le_atanUnitHi hx ‹_›
  · have := atanUnitLo_le (inv_pos.2 hx) (inv_le_one_of_one_le₀ (not_le.1 ‹_›).le)
    have := lt_piHi
    rw [arctan_complement hx, Rat.cast_sub, Rat.cast_div, Rat.cast_ofNat]
    linarith

end Student
