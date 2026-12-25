import Shipped
import Mathlib.Data.Matrix.ColumnRowPartitioned
import Mathlib.LinearAlgebra.Matrix.Block

/-! Soundness and completeness of the fraction-free elimination in `exact_design.adjugate`. -/

namespace Planner

open Matrix Finset

variable {n : Type*} [Fintype n] [DecidableEq n]

/-- One pass of the Python loop on `[information | I]` and `previous`, with floor division. -/
def step (s : Matrix n (n ⊕ n) ℤ × ℤ) (i : n) : Option (Matrix n (n ⊕ n) ℤ × ℤ) :=
  let pivot := s.1 i (.inl i)
  if pivot ≤ 0 then none else
    some (fun r c ↦ if r = i then s.1 i c
      else (pivot * s.1 r c - s.1 r (.inl i) * s.1 i c).fdiv s.2, pivot)

/-- `exact_design.adjugate`, with pivots visited in index order. -/
def adjugate {p : ℕ} (M : Matrix (Fin p) (Fin p) ℤ) :
    Option (Matrix (Fin p) (Fin p) ℤ × ℤ) :=
  ((List.finRange p).foldlM step (fromCols M 1, 1)).map fun s ↦ (s.1.toCols₂, s.2)

/-- The identity with the columns in `s` replaced by those of `M`. -/
def mixed (M : Matrix n n ℤ) (s : Finset n) : Matrix n n ℤ :=
  fun r c ↦ if c ∈ s then M r c else (1 : Matrix n n ℤ) r c

/-- After visiting `s`, the array is `adj(E) [M | I]` and `previous` is `det E`. -/
def state (M : Matrix n n ℤ) (s : Finset n) : Matrix n (n ⊕ n) ℤ × ℤ :=
  ((mixed M s).adjugate * fromCols M 1, (mixed M s).det)

omit [Fintype n] in
theorem mixed_insert (M : Matrix n n ℤ) (s : Finset n) (i : n) :
    mixed M (insert i s) = (mixed M s).updateCol i fun r ↦ M r i := by
  ext r c
  by_cases h : c = i
  · subst h; simp [mixed]
  · simp [mixed, h]

theorem pivot_eq (M : Matrix n n ℤ) (s : Finset n) (i : n) :
    (state M s).1 i (.inl i) = (state M (insert i s)).2 := by
  rw [state, state, mixed_insert, ← cramer_apply, cramer_eq_adjugate_mulVec]
  simp [Matrix.mul_apply, mulVec, dotProduct]

/-- Both row updates, before division, are exact multiples of the next adjugate. -/
theorem update_eq (M : Matrix n n ℤ) (s : Finset n) (i : n)
    (h : (mixed M (insert i s)).det ≠ 0) (r j : n) :
    (if r = i then (mixed M s).adjugate i j else
      (mixed M (insert i s)).det * (mixed M s).adjugate r j -
        ((mixed M s).adjugate *ᵥ fun a ↦ M a i) r * (mixed M s).adjugate i j) =
      (if r = i then 1 else (mixed M s).det) * (mixed M (insert i s)).adjugate r j := by
  set E := mixed M s
  set E' := mixed M (insert i s)
  set v := E.adjugate *ᵥ fun a ↦ M a i
  have hE : E' = E.updateCol i fun a ↦ M a i := mixed_insert M s i
  have hv : v i = E'.det := by
    rw [hE, ← cramer_apply, cramer_eq_adjugate_mulVec]
  have hT : E.adjugate * E' = (E.det • (1 : Matrix n n ℤ)).updateCol i v := by
    rw [hE, mul_updateCol, adjugate_mul]
  let Y : Matrix n n ℤ := fun r j ↦ if r = i then E.adjugate i j else
    E'.det * E.adjugate r j - v r * E.adjugate i j
  let Z : Matrix n n ℤ := fun r j ↦ (if r = i then 1 else E.det) * E'.adjugate r j
  have hY : Y * E' = Z * E' := by
    ext r c
    have h1 (r : n) : ∑ j, E.adjugate r j * E' j c =
        if c = i then v r else E.det * (1 : Matrix n n ℤ) r c := by
      rw [← Matrix.mul_apply, hT, updateCol_apply]; rfl
    have h2 : (Z * E') r c = (if r = i then 1 else E.det) *
        (E'.det * (1 : Matrix n n ℤ) r c) := by
      have := congrFun (congrFun (adjugate_mul E') r) c
      rw [Matrix.mul_apply] at this
      rw [Matrix.mul_apply]
      simp only [Z, mul_assoc, ← mul_sum]
      rw [this]
      rfl
    rw [h2, Matrix.mul_apply]
    by_cases hr : r = i
    · subst hr
      simp only [Y, ite_true, h1, one_mul]
      by_cases hc : c = r
      · subst hc; simp [hv]
      · simp [hc, Matrix.one_apply_ne' hc]
    · simp only [Y, hr, ite_false, sub_mul, sum_sub_distrib, mul_assoc, ← mul_sum, h1]
      by_cases hc : c = i
      · subst hc; simp [hv, Matrix.one_apply_ne hr, mul_comm]
      · simp [hc, Matrix.one_apply_ne' hc]; ring
  have hYZ : Y = Z := by
    have := congrArg (· * E'.adjugate) hY
    simp only [Matrix.mul_assoc, mul_adjugate, Matrix.mul_smul, Matrix.mul_one] at this
    ext a b
    exact mul_left_cancel₀ h (congrFun (congrFun this a) b)
  exact congrFun (congrFun hYZ r) j

/-- Every floor division is exact, so a positive pivot advances the invariant. -/
theorem step_state (M : Matrix n n ℤ) (s : Finset n) (i : n) (hs : 0 < (state M s).2) :
    step (state M s) i =
      if (state M (insert i s)).2 ≤ 0 then none else some (state M (insert i s)) := by
  unfold step
  simp only [pivot_eq]
  split_ifs with h
  · rfl
  have hd' : (mixed M (insert i s)).det ≠ 0 := fun h0 ↦ h (by simp [state, h0])
  have key (r j) := update_eq M s i hd' r j
  have hv (r : n) : (state M s).1 r (.inl i) =
      ((mixed M s).adjugate *ᵥ fun a ↦ M a i) r := by
    simp [state, Matrix.mul_apply, mulVec, dotProduct]
  congr 2
  ext r c
  by_cases hr : r = i
  · subst hr
    simp only [ite_true, state, Matrix.mul_apply]
    refine sum_congr rfl fun j _ ↦ ?_
    have := key r j
    simp only [ite_true, one_mul] at this
    rw [this]
  · have hnum : (state M (insert i s)).2 * (state M s).1 r c -
        (state M s).1 r (.inl i) * (state M s).1 i c =
        (state M s).2 * (state M (insert i s)).1 r c := by
      rw [hv]
      simp only [state, Matrix.mul_apply, mul_sum, ← sum_sub_distrib]
      refine sum_congr rfl fun j _ ↦ ?_
      have := key r j
      simp only [hr, ite_false] at this
      rw [← mul_assoc, ← mul_assoc, ← mul_assoc, ← sub_mul, this]
    simp only [hr, ite_false, hnum]
    exact Int.mul_fdiv_cancel_left _ hs.ne'

theorem foldlM_state (M : Matrix n n ℤ) (l : List n) (s : Finset n)
    (hs : 0 < (state M s).2) {t : Matrix n (n ⊕ n) ℤ × ℤ}
    (h : l.foldlM step (state M s) = some t) :
    t = state M (s ∪ l.toFinset) ∧ 0 < t.2 := by
  induction l generalizing s with
  | nil =>
    obtain rfl : state M s = t := by simpa using h
    simpa using hs
  | cons i l ih =>
    rw [List.foldlM_cons, step_state M s i hs] at h
    split_ifs at h with hp
    · simp at h
    · have := ih (insert i s) (not_le.mp hp) (by simpa using h)
      simpa [insert_union, union_insert] using this

theorem state_empty (M : Matrix n n ℤ) : state M ∅ = (fromCols M 1, 1) := by
  have h : mixed M ∅ = 1 := by ext r c; simp [mixed]
  simp [state, h]

/-- Any returned pair is the classical adjugate and a positive determinant. -/
theorem adjugate_sound {p : ℕ} {M a : Matrix (Fin p) (Fin p) ℤ} {d : ℤ}
    (h : adjugate M = some (a, d)) : a = M.adjugate ∧ d = M.det ∧ 0 < d := by
  obtain ⟨t, ht, hta⟩ := Option.map_eq_some_iff.mp h
  rw [← state_empty] at ht
  obtain ⟨rfl, hpos⟩ := foldlM_state M _ ∅ (by simp [state_empty]) ht
  have hu : mixed M (∅ ∪ (List.finRange p).toFinset) = M := by ext r c; simp [mixed]
  simp only [state, hu, mul_fromCols, toCols₂_fromCols, Matrix.mul_one,
    Prod.mk.injEq] at hta hpos
  exact ⟨hta.1.symm, hta.2.symm, hta.2 ▸ hpos⟩

/-- The returned pair passes the exact inverse check used by the efficiency theorem. -/
theorem adjugate_mul_eq {p : ℕ} {M a : Matrix (Fin p) (Fin p) ℤ} {d : ℤ}
    (h : adjugate M = some (a, d)) : 0 < d ∧ M * a = d • 1 := by
  obtain ⟨rfl, rfl, hd⟩ := adjugate_sound h
  exact ⟨hd, mul_adjugate M⟩

/-- Dividing by a positive common factor, as `efficiency` does, preserves the check. -/
theorem reduced_mul_eq {M a : Matrix n n ℤ} {d g : ℤ} (hd : 0 < d) (h : M * a = d • 1)
    (hg : 0 < g) (hgd : g ∣ d) (hga : ∀ i j, g ∣ a i j) :
    0 < d.fdiv g ∧ M * a.map (·.fdiv g) = d.fdiv g • 1 := by
  obtain ⟨e, rfl⟩ := hgd
  have ha : a = g • a.map (·.fdiv g) := by
    ext i j
    simp [Int.mul_fdiv_cancel' (hga i j)]
  rw [Int.mul_fdiv_cancel_left _ hg.ne']
  refine ⟨pos_of_mul_pos_right hd hg.le, ?_⟩
  rw [ha, Matrix.mul_smul, mul_smul] at h
  ext i j
  exact mul_left_cancel₀ hg.ne' (congrFun (congrFun h i) j)

/-- The loop succeeds on every positive definite matrix. -/
theorem adjugate_complete {p : ℕ} {M : Matrix (Fin p) (Fin p) ℤ} (hM : (real M).PosDef) :
    adjugate M = some (M.adjugate, M.det) := by
  have hpos (s : Finset (Fin p)) : 0 < (state M s).2 := by
    have hb : (toBlock (mixed M s) (¬· ∈ s) (¬· ∈ s)) = 1 := by
      ext i j
      simp [mixed, j.2, Matrix.one_apply, Subtype.ext_iff]
    have hdet : (mixed M s).det = (toBlock (mixed M s) (· ∈ s) (· ∈ s)).det := by
      rw [twoBlockTriangular_det' _ (· ∈ s), hb, det_one, mul_one]
      · congr!
      · intro i hi j hj
        simp [mixed, hj, Matrix.one_apply_ne (ne_of_mem_of_not_mem hi hj)]
    have hsub : real (toBlock (mixed M s) (· ∈ s) (· ∈ s)) =
        (real M).submatrix Subtype.val Subtype.val := by
      ext i j
      simp [mixed, j.2]
    have h := (hM.submatrix (e := (Subtype.val : {i // i ∈ s} → Fin p))
      Subtype.val_injective).det_pos
    rw [← hsub] at h
    change 0 < (mixed M s).det
    rw [hdet]
    exact_mod_cast (Int.cast_det (R := ℝ) (toBlock (mixed M s) (· ∈ s) (· ∈ s))) ▸ h
  have hfold (l : List (Fin p)) (s : Finset (Fin p)) :
      (l.foldlM step (state M s)).isSome := by
    induction l generalizing s with
    | nil => simp
    | cons i l ih =>
      rw [List.foldlM_cons, step_state M s i (hpos s), ite_eq_right (hpos _).not_ge]
      simpa using ih (insert i s)
  obtain ⟨t, ht⟩ := Option.isSome_iff_exists.mp (hfold (List.finRange p) ∅)
  rw [state_empty] at ht
  have h : adjugate M = some (t.1.toCols₂, t.2) := by rw [adjugate, ht]; rfl
  obtain ⟨h1, h2, -⟩ := adjugate_sound h
  rw [h, h1, h2]

end Planner
