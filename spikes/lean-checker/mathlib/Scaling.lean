import Rounding

/-! From binary64 design and pool rows to `reported_bound`, through the integer conversion
`exact_design.integer_rows` and the row slices of `certificates.efficiency`. -/

namespace Planner

open Matrix Finset Spike.Linear

section Scale

variable {a : Type*} [Fintype a] {p : ℕ}

/-- `scale = max(d for _, d in ratios)`. `as_integer_ratio` returns lowest terms with a
positive denominator, which is `Rat.num` over `Rat.den`. -/
def commonScale (M : Matrix a (Fin p) ℚ) : ℕ :=
  univ.sup fun ij : a × Fin p ↦ (M ij.1 ij.2).den

/-- `exact_design.integer_rows`: each entry `n / d` becomes `n * (scale // d)`. -/
def integerRows (M : Matrix a (Fin p) ℚ) : Matrix a (Fin p) ℤ :=
  fun i j ↦ (M i j).num * (commonScale M / (M i j).den : ℕ)

/-- The denominator in lowest terms is a power of two. -/
def IsDyadic (x : ℚ) : Prop := ∃ t : ℕ, x.den = 2 ^ t

/-- Every finite binary64 value is dyadic. -/
theorem isDyadic_of_finite64 {x : ℚ} (h : Finite64 x) : IsDyadic x := by
  obtain ⟨m, e, -, -, -, hx⟩ := h
  have hd : x.den ∣ 2 ^ (-e).toNat := by
    rcases le_total 0 e with he | he
    · obtain ⟨n, rfl⟩ := Int.eq_ofNat_of_zero_le he
      have : x = ((m * 2 ^ n : ℤ) : ℚ) := by
        rw [hx, Rat.zpow_natCast]
        push_cast
        rfl
      rw [this, Rat.den_intCast]
      exact one_dvd _
    · obtain ⟨n, rfl⟩ := Int.exists_eq_neg_ofNat he
      have : x = Rat.divInt m ((2 ^ n : ℕ) : ℤ) := by
        rw [hx, Rat.zpow_neg, Rat.zpow_natCast, Rat.divInt_eq_div, div_eq_mul_inv]
        push_cast
        rfl
      rw [this, neg_neg, Int.toNat_natCast]
      exact_mod_cast Rat.den_dvd m ((2 ^ n : ℕ) : ℤ)
  obtain ⟨t, -, ht⟩ := (Nat.dvd_prime_pow Nat.prime_two).1 hd
  exact ⟨t, ht⟩

variable {M : Matrix a (Fin p) ℚ}

theorem commonScale_pos [Nonempty a] [NeZero p] (M : Matrix a (Fin p) ℚ) :
    0 < commonScale M := by
  obtain ⟨i⟩ := ‹Nonempty a›
  exact (M i 0).den_pos.trans_le
    (le_sup (f := fun ij : a × Fin p ↦ (M ij.1 ij.2).den) (mem_univ (i, 0)))

/-- The largest power-of-two denominator is a common denominator. -/
theorem den_dvd_commonScale (h : ∀ i j, IsDyadic (M i j)) (i : a) (j : Fin p) :
    (M i j).den ∣ commonScale M := by
  obtain ⟨⟨u, v⟩, -, hmax⟩ := exists_mem_eq_sup (univ : Finset (a × Fin p))
    ⟨(i, j), mem_univ _⟩ fun ij ↦ (M ij.1 ij.2).den
  have hle : (M i j).den ≤ commonScale M :=
    le_sup (f := fun ij : a × Fin p ↦ (M ij.1 ij.2).den) (mem_univ (i, j))
  have hmax : commonScale M = (M u v).den := hmax
  obtain ⟨s, hs⟩ := h i j
  obtain ⟨t, ht⟩ := h u v
  rw [hmax, hs, ht] at hle ⊢
  exact Nat.pow_dvd_pow 2 ((Nat.pow_le_pow_iff_right one_lt_two).1 hle)

/-- The integer rows are the input rows times the common scale, with no rounding. -/
theorem real_integerRows (h : ∀ i j, IsDyadic (M i j)) :
    real (integerRows M) = (commonScale M : ℝ) • M.map (Rat.cast : ℚ → ℝ) := by
  ext i j
  obtain ⟨t, ht⟩ := den_dvd_commonScale h i j
  have hd : 0 < (M i j).den := (M i j).den_pos
  have hq : commonScale M / (M i j).den = t := by rw [ht, Nat.mul_div_cancel_left _ hd]
  have hr : ((M i j : ℚ) : ℝ) = (M i j).num / (M i j).den := Rat.cast_def _
  have hd' : ((M i j).den : ℝ) ≠ 0 := by exact_mod_cast hd.ne'
  have hs : (commonScale M : ℝ) = (M i j).den * t := by exact_mod_cast ht
  have hn : integerRows M i j = (M i j).num * (t : ℤ) := by rw [integerRows, hq]
  change ((integerRows M i j : ℤ) : ℝ) = (commonScale M : ℝ) * ((M i j : ℚ) : ℝ)
  rw [hn, hr, hs, mul_div_assoc', eq_div_iff hd']
  push_cast
  ring

end Scale

section Layout

variable {e k c q p : ℕ}

/-- `np.vstack((rows[:existing], rows[n - centers : n]))` with `n = e + k + c`. -/
def fixedRows {R : Type*} (D : Matrix (Fin (e + k + c)) (Fin p) R) :
    Matrix (Fin e ⊕ Fin c) (Fin p) R :=
  fromRows (D.submatrix (fun i ↦ Fin.castAdd c (Fin.castAdd k i)) id)
    (D.submatrix (Fin.natAdd (e + k)) id)

/-- The `k` rows between the existing rows and the reserved centers. -/
def addedRow (i : Fin k) : Fin (e + k + c) := Fin.castAdd c (Fin.natAdd e i)

/-- Production order (existing, added, centers) against (existing, centers), added. -/
def layout : Fin (e + k + c) ≃ (Fin e ⊕ Fin c) ⊕ Fin k :=
  (finSumFinEquiv.symm.trans (finSumFinEquiv.symm.sumCongr (Equiv.refl _))).trans
    ((Equiv.sumAssoc _ _ _).trans
      (((Equiv.refl _).sumCongr (Equiv.sumComm _ _)).trans (Equiv.sumAssoc _ _ _).symm))

/-- The exact D fraction `certificates.efficiency` passes to `_down`, starting from the
binary64 rows: one common scale for the stacked design and pool, then the row slices. -/
def productionFraction [NeZero q] (design : Matrix (Fin (e + k + c)) (Fin p) ℚ)
    (pool : Matrix (Fin q) (Fin p) ℚ) : Option ℚ :=
  let rows := integerRows (fromRows design pool)
  dFraction rows.toRows₁ (fixedRows rows.toRows₁) rows.toRows₂ k

/-- Rows whose added part is drawn from the pool are the fixed rows and those pool rows,
reordered by `layout`. -/
theorem layout_rows {R : Type*} (D : Matrix (Fin (e + k + c)) (Fin p) R)
    (X : Matrix (Fin q) (Fin p) R) (pick : Fin k → Fin q)
    (h : ∀ i j, D (addedRow i) j = X (pick i) j) :
    D = (fromRows (fixedRows D) (X.submatrix pick id)).submatrix layout id := by
  ext i j
  obtain ⟨y, rfl⟩ := layout.symm.surjective i
  rw [submatrix_apply, Equiv.apply_symm_apply]
  rcases y with (y | y) | y
  · rfl
  · rfl
  · exact h y j

/-- The information matrix `rowsᵀ rows` of exact rational rows, over the reals. -/
noncomputable def information {b : Type*} [Fintype b] (M : Matrix b (Fin p) ℚ) :
    Matrix (Fin p) (Fin p) ℝ :=
  (M.map (Rat.cast : ℚ → ℝ))ᵀ * M.map (Rat.cast : ℚ → ℝ)

/-- The reported D bound from binary64 model rows. If every added row is a pool row and
the exact path yields `b`, then the reported `r` lies in `[0, 1]` and bounds the D
efficiency of the design against every full-rank competitor that keeps the fixed rows and
puts nonnegative weights totaling at most `k` on the pool. -/
theorem production_bound [NeZero p] [NeZero q]
    {design : Matrix (Fin (e + k + c)) (Fin p) ℚ} {pool : Matrix (Fin q) (Fin p) ℚ}
    (hdesign : ∀ i j, Finite64 (design i j)) (hpool : ∀ i j, Finite64 (pool i j))
    (hpick : ∀ i : Fin k, ∃ x, design (addedRow i) = pool x)
    {b r : ℚ} (hb : productionFraction design pool = some b) (hr : Down b r) :
    0 ≤ r ∧ r ≤ 1 ∧ ∀ w : Fin q → ℝ, (∀ i, 0 ≤ w i) → ∑ i, w i ≤ k →
      0 < (competitor (information (fixedRows design)) (pool.map Rat.cast) w).det →
      (r : ℝ) ≤ dEfficiency (information design)
        (competitor (information (fixedRows design)) (pool.map Rat.cast) w) := by
  choose pick hpick using hpick
  have hdy : ∀ i j, IsDyadic (fromRows design pool i j) := by
    rintro (i | i) j
    · exact isDyadic_of_finite64 (hdesign i j)
    · exact isDyadic_of_finite64 (hpool i j)
  have hs : (0 : ℝ) < commonScale (fromRows design pool) :=
    Nat.cast_pos.mpr (commonScale_pos _)
  have hreal := real_integerRows hdy
  have entry (i) (j) := congrFun (congrFun hreal i) j
  have hrows := layout_rows (integerRows (fromRows design pool)).toRows₁
    (integerRows (fromRows design pool)).toRows₂ pick fun i j ↦ by
      have h : fromRows design pool (.inl (addedRow i)) j =
          fromRows design pool (.inr (pick i)) j := congrFun (hpick i) j
      simp only [toRows₁_apply, toRows₂_apply, integerRows, h]
  have hD : real (integerRows (fromRows design pool)).toRows₁ =
      (commonScale (fromRows design pool) : ℝ) • design.map Rat.cast :=
    funext₂ fun i j ↦ entry (.inl i) j
  have hF : real (fixedRows (integerRows (fromRows design pool)).toRows₁) =
      (commonScale (fromRows design pool) : ℝ) • (fixedRows design).map Rat.cast := by
    ext i j
    rcases i with i | i <;> exact entry (.inl _) j
  have hX : real (integerRows (fromRows design pool)).toRows₂ =
      (commonScale (fromRows design pool) : ℝ) • pool.map Rat.cast :=
    funext₂ fun i j ↦ entry (.inr i) j
  have hb' : dFraction (integerRows (fromRows design pool)).toRows₁
      (fixedRows (integerRows (fromRows design pool)).toRows₁)
      (integerRows (fromRows design pool)).toRows₂ (Fintype.card (Fin k)) = some b := by
    rw [Fintype.card_fin]
    exact hb
  have := reported_bound hs hD hF hX pick layout hrows hb' hr
  rw [Fintype.card_fin] at this
  exact this

end Layout

end Planner
