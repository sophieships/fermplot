import AtanBounds
import Mathlib.Algebra.Order.Floor.Semiring
import Mathlib.Data.Nat.Sqrt
import Mathlib.Data.Rat.Floor
import Mathlib.Tactic.GCongr
import Mathlib.Tactic.NormNum
import StudentCdf

/-!
# An executable test that rationals bracket a Student t quantile

`brackets95 df lo hi` evaluates the recurrence for `mass` with every radical, arctangent and `π`
rounded outward, so `true` proves that the one-sided 95% quantile lies strictly between `lo` and
`hi`. The endpoints are arbitrary rationals. Radicals are rounded to a grid of `10⁻²⁴`; for odd `df`
the arctangent and `π` enclosures, at most `10⁻¹⁹` wide, set the resolution.
-/

namespace Student

/-! ## Square roots -/

/-- Lower bound for `√x`, a multiple of `10⁻²⁴`. -/
def sqrtDown (x : ℚ) : ℚ := Nat.sqrt ⌊x * 10 ^ 48⌋₊ / 10 ^ 24

/-- Upper bound for `√x`, a multiple of `10⁻²⁴`. -/
def sqrtUp (x : ℚ) : ℚ := (Nat.sqrt ⌊x * 10 ^ 48⌋₊ + 1) / 10 ^ 24

theorem sqrtDown_nonneg (x : ℚ) : 0 ≤ sqrtDown x := by
  rw [sqrtDown]
  positivity

theorem sqrtUp_pos (x : ℚ) : 0 < sqrtUp x := by
  rw [sqrtUp]
  positivity

theorem sqrtDown_le {x : ℚ} (hx : 0 ≤ x) : (sqrtDown x : ℝ) ≤ √(x : ℝ) := by
  have root : ((Nat.sqrt ⌊x * 10 ^ 48⌋₊ : ℚ)) ^ 2 ≤ ⌊x * 10 ^ 48⌋₊ := by
    exact_mod_cast Nat.sqrt_le' _
  have floor : (⌊x * 10 ^ 48⌋₊ : ℚ) ≤ x * 10 ^ 48 := Nat.floor_le (by positivity)
  have : sqrtDown x ^ 2 ≤ x := by
    rw [sqrtDown, div_pow, div_le_iff₀ (by positivity)]
    linarith
  exact Real.le_sqrt_of_sq_le (by exact_mod_cast this)

theorem le_sqrtUp (x : ℚ) : √(x : ℝ) ≤ sqrtUp x := by
  have root (n : ℕ) : (n : ℚ) + 1 ≤ ((Nat.sqrt n : ℚ) + 1) ^ 2 := by
    exact_mod_cast Nat.succ_le_of_lt (Nat.lt_succ_sqrt' n)
  have root := root ⌊x * 10 ^ 48⌋₊
  have floor : x * 10 ^ 48 < ⌊x * 10 ^ 48⌋₊ + 1 := Nat.lt_floor_add_one _
  have : x ≤ sqrtUp x ^ 2 := by
    rw [sqrtUp, div_pow, le_div_iff₀ (by positivity)]
    linarith
  exact Real.sqrt_le_iff.2 ⟨by exact_mod_cast (sqrtUp_pos x).le, by exact_mod_cast this⟩

/-! ## The recurrence over the rationals -/

/-- `integral` at rational arguments. -/
def integralRat (θ s c : ℚ) : ℕ → ℚ
  | 0 => θ
  | 1 => s
  | n + 2 => ((n + 1) * integralRat θ s c n + s * c ^ (n + 1)) / (n + 2)

theorem integralRat_cast (θ s c : ℚ) (n : ℕ) :
    (integralRat θ s c n : ℝ) = integral θ s c n := by
  induction n using Nat.twoStepInduction with
  | zero => rfl
  | one => rfl
  | more n ih _ =>
    rw [integralRat, integral, ← ih]
    push_cast
    rfl

theorem integral_mono {θ θ' s s' c c' : ℝ} (hs : 0 ≤ s) (hc : 0 ≤ c) (hθ : θ ≤ θ') (hs' : s ≤ s')
    (hc' : c ≤ c') (n : ℕ) : integral θ s c n ≤ integral θ' s' c' n := by
  have := hs.trans hs'
  induction n using Nat.twoStepInduction with
  | zero => exact hθ
  | one => exact hs'
  | more n ih _ =>
    rw [integral, integral]
    gcongr

/-! ## Bounds on `mass` -/

/-- Lower bound for `mass (df - 1) (arctan (x / √df))`. -/
def massLo (df : ℕ) (x : ℚ) : ℚ :=
  integralRat (atanLo (sqrtDown (x ^ 2 / df))) (sqrtDown (x ^ 2 / (df + x ^ 2)))
    (sqrtDown (df / (df + x ^ 2))) (df - 1)

/-- Upper bound for `mass (df - 1) (arctan (x / √df))`. -/
def massHi (df : ℕ) (x : ℚ) : ℚ :=
  integralRat (atanHi (sqrtUp (x ^ 2 / df))) (sqrtUp (x ^ 2 / (df + x ^ 2)))
    (sqrtUp (df / (df + x ^ 2))) (df - 1)

/-- Lower bound for `mass (df - 1) (π / 2)`. -/
def fullLo (df : ℕ) : ℚ := integralRat (piLo / 2) 1 0 (df - 1)

/-- Upper bound for `mass (df - 1) (π / 2)`. -/
def fullHi (df : ℕ) : ℚ := integralRat (piHi / 2) 1 0 (df - 1)

theorem fullLo_le (df : ℕ) : (fullLo df : ℝ) ≤ mass (df - 1) (Real.pi / 2) := by
  rw [fullLo, integralRat_cast, mass_pi_div_two]
  have := piLo_lt
  exact integral_mono (by simp) (by simp) (by push_cast; linarith) (by simp) (by simp) _

theorem le_fullHi (df : ℕ) : mass (df - 1) (Real.pi / 2) ≤ fullHi df := by
  rw [fullHi, integralRat_cast, mass_pi_div_two]
  have := lt_piHi
  exact integral_mono (by simp) le_rfl (by push_cast; linarith) (by simp) (by simp) _

theorem div_sqrt_eq {x : ℚ} (hx : 0 ≤ x) (df : ℕ) :
    (x : ℝ) / √df = √((x ^ 2 / df : ℚ) : ℝ) := by
  push_cast
  rw [Real.sqrt_div (sq_nonneg _), Real.sqrt_sq (by exact_mod_cast hx)]

theorem atanLo_le_of_nonneg {x : ℚ} (hx : 0 ≤ x) : (atanLo x : ℝ) ≤ Real.arctan x := by
  obtain rfl | hx := hx.eq_or_lt
  · rw [show atanLo 0 = 0 by decide +kernel]
    simp
  · exact atanLo_le x hx

theorem massLo_le {df : ℕ} (hdf : 0 < df) {x : ℚ} (hx : 0 ≤ x) :
    (massLo df x : ℝ) ≤ mass (df - 1) (Real.arctan (x / √df)) := by
  have θ := (atanLo_le_of_nonneg (sqrtDown_nonneg (x ^ 2 / df))).trans
    (Real.arctan_mono (sqrtDown_le (by positivity)))
  have s := sqrtDown_le (x := x ^ 2 / (df + x ^ 2)) (by positivity)
  have c := sqrtDown_le (x := df / (df + x ^ 2)) (by positivity)
  rw [← div_sqrt_eq hx] at θ
  rw [Rat.cast_div, Rat.cast_add, Rat.cast_pow, Rat.cast_natCast] at s c
  rw [massLo, integralRat_cast, mass_arctan_scaled _ hdf (Rat.cast_nonneg.2 hx)]
  exact integral_mono (Rat.cast_nonneg.2 (sqrtDown_nonneg _))
    (Rat.cast_nonneg.2 (sqrtDown_nonneg _)) θ s c _

theorem le_massHi {df : ℕ} (hdf : 0 < df) {x : ℚ} (hx : 0 ≤ x) :
    mass (df - 1) (Real.arctan (x / √df)) ≤ massHi df x := by
  have θ := (Real.arctan_mono (le_sqrtUp (x ^ 2 / df))).trans (le_atanHi _ (sqrtUp_pos _))
  have s := le_sqrtUp (x ^ 2 / (df + x ^ 2))
  have c := le_sqrtUp (df / (df + x ^ 2))
  rw [← div_sqrt_eq hx] at θ
  rw [Rat.cast_div, Rat.cast_add, Rat.cast_pow, Rat.cast_natCast] at s c
  rw [massHi, integralRat_cast, mass_arctan_scaled _ hdf (Rat.cast_nonneg.2 hx)]
  exact integral_mono (Real.sqrt_nonneg _) (Real.sqrt_nonneg _) θ s c _

/-! ## The interval test -/

/-- Certifies that `x` is positive and strictly below the one-sided 95% quantile. -/
def belowQuantile95 (df : ℕ) (x : ℚ) : Bool :=
  decide (0 < df) && decide (0 < x) && decide (10 * massHi df x < 9 * fullLo df)

/-- Certifies that `x` is positive and strictly above the one-sided 95% quantile. -/
def aboveQuantile95 (df : ℕ) (x : ℚ) : Bool :=
  decide (0 < df) && decide (0 < x) && decide (9 * fullHi df < 10 * massLo df x)

/-- Certifies that the one-sided 95% quantile lies strictly between `lo` and `hi`. -/
def brackets95 (df : ℕ) (lo hi : ℚ) : Bool := belowQuantile95 df lo && aboveQuantile95 df hi

theorem lt_of_belowQuantile95 {df : ℕ} {x : ℚ} (h : belowQuantile95 df x = true) {q : ℝ}
    (hq : IsQuantile95 df q) : (x : ℝ) < q := by
  simp only [belowQuantile95, Bool.and_eq_true, decide_eq_true_eq] at h
  obtain ⟨⟨hdf, hx⟩, h⟩ := h
  have h : (10 * massHi df x : ℝ) < 9 * fullLo df := by exact_mod_cast h
  have := le_massHi hdf hx.le
  have := fullLo_le df
  rw [lt_quantile95_iff hdf hq]
  linarith

theorem lt_of_aboveQuantile95 {df : ℕ} {x : ℚ} (h : aboveQuantile95 df x = true) {q : ℝ}
    (hq : IsQuantile95 df q) : q < x := by
  simp only [aboveQuantile95, Bool.and_eq_true, decide_eq_true_eq] at h
  obtain ⟨⟨hdf, hx⟩, h⟩ := h
  have h : (9 * fullHi df : ℝ) < 10 * massLo df x := by exact_mod_cast h
  have := massLo_le hdf hx.le
  have := le_fullHi df
  rw [quantile95_lt_iff hdf hq]
  linarith

/-- For an accepted interval, `cdf df y = 19 / 20` has exactly one real solution, and it lies
strictly inside. -/
theorem brackets95_sound {df : ℕ} {lo hi : ℚ} (h : brackets95 df lo hi = true) :
    ∃ q ∈ Set.Ioo (lo : ℝ) hi, ∀ y, cdf df y = 19 / 20 ↔ y = q := by
  rw [brackets95, Bool.and_eq_true] at h
  have hdf : 0 < df := by
    have := h.1
    simp only [belowQuantile95, Bool.and_eq_true, decide_eq_true_eq] at this
    exact this.1.1
  obtain ⟨q, hq, unique⟩ := existsUnique_cdf hdf
  have root := (cdf_eq_iff hdf q).1 hq
  exact ⟨q, ⟨lt_of_belowQuantile95 h.1 root, lt_of_aboveQuantile95 h.2 root⟩,
    fun y => ⟨unique y, fun e => e ▸ hq⟩⟩

/-- The distribution function is strictly below 95% at `lo` and strictly above it at `hi`. -/
theorem cdf_of_brackets95 {df : ℕ} {lo hi : ℚ} (h : brackets95 df lo hi = true) :
    cdf df lo < 19 / 20 ∧ 19 / 20 < cdf df hi := by
  obtain ⟨q, ⟨left, right⟩, root⟩ := brackets95_sound h
  rw [brackets95, belowQuantile95, Bool.and_eq_true, Bool.and_eq_true, Bool.and_eq_true] at h
  have hdf : 0 < df := of_decide_eq_true h.1.1.1
  rw [← (root q).2 rfl]
  exact ⟨cdf_strictMono hdf left, cdf_strictMono hdf right⟩

end Student
