import RowBox

/-! The order of the training rows does not change a decision. A reordering is an injective map
`σ : Fin n → Fin n`, and the reordered design is `fun i => X (σ i)`. -/

open Lean.Grind Std
namespace Spike.Linear

variable {n p : Nat} {σ : Fin n → Fin n}

/-- A row map that repeats no row drops none. -/
theorem reorder_onto (h : Function.Injective σ) (j : Fin n) : ∃ i, σ i = j := by
  refine Classical.byContradiction fun none => ?_
  have distinct : (j :: (List.finRange n).map σ).Nodup := by
    refine List.nodup_cons.mpr ⟨fun mem => ?_, ?_⟩
    · obtain ⟨i, _, hi⟩ := List.mem_map.mp mem
      exact none ⟨i, hi⟩
    · exact List.pairwise_map.mpr ((List.nodup_finRange n).imp fun ne eq => ne (h eq))
  have := distinct.length_le_of_subset (l₂ := List.finRange n) fun i _ => List.mem_finRange i
  simp only [List.length_cons, List.length_map, List.length_finRange] at this
  omega

private theorem exists_reorder (h : Function.Injective σ) (P : Fin n → Prop) :
    (∃ i, P (σ i)) ↔ ∃ i, P i :=
  ⟨fun ⟨i, hi⟩ => ⟨σ i, hi⟩, fun ⟨j, hj⟩ => by
    obtain ⟨i, rfl⟩ := reorder_onto h j
    exact ⟨i, hj⟩⟩

private theorem forall_reorder (h : Function.Injective σ) (P : Fin n → Prop) :
    (∀ i, P (σ i)) ↔ ∀ i, P i :=
  ⟨fun all j => by
    obtain ⟨i, rfl⟩ := reorder_onto h j
    exact all i, fun all i => all (σ i)⟩

section Ring
variable {R : Type} [CommRing R]

/-- Reordering both vectors is multiplication by a permutation matrix, whose transpose undoes it. -/
theorem dot_reorder (h : Function.Injective σ) (x y : Vec n R) :
    dot (fun i => x (σ i)) (fun i => y (σ i)) = dot x y := by
  let P : Mat n n R := fun i => unit (σ i)
  have apply (z : Vec n R) : mv P z = fun i => z (σ i) := funext fun i => dot_unit (σ i) z
  rw [← apply y, adjoint]
  congr 1
  funext j
  obtain ⟨i, rfl⟩ := reorder_onto h j
  have column : tr P (σ i) = unit i := by
    funext k
    simp only [tr, P, unit, h.eq_iff, eq_comm]
  change dot (tr P (σ i)) _ = _
  rw [column, dot_unit]

theorem gram_reorder (h : Function.Injective σ) (X : Mat n p R) :
    gram (fun i => X (σ i)) = gram X :=
  funext fun a => funext fun b => dot_reorder h (tr X a) (tr X b)

/-- The reordered design has the same exact inverses, so every exact leverage is unchanged. -/
theorem rightInverse_reorder (h : Function.Injective σ) (X : Mat n p R) (B : Mat p p R) :
    RightInverse (fun i => X (σ i)) B ↔ RightInverse X B := by
  rw [RightInverse, gram_reorder h, RightInverse]

end Ring

/-- **Gram certificate.** One certificate serves every order of the rows. -/
theorem gramCheck_reorder (h : Function.Injective σ) (X : Mat n p Rat) (D : Inverse p) :
    gramCheck (fun i => X (σ i)) D = gramCheck X D := by
  rw [gramCheck, gram_reorder h, gramCheck]

/-- **Box decision.** Both outcomes are unchanged, at the same certificate, box and slack. -/
theorem rowBoxWithin_reorder (h : Function.Injective σ) (X : Mat n p Rat) (D : Inverse p)
    (c r : Vec p Rat) (s : Rat) :
    rowBoxWithin (fun i => X (σ i)) D c r s = rowBoxWithin X D c r s := by
  rw [Bool.eq_iff_iff, rowBoxWithin_iff, rowBoxWithin_iff, gramCheck_reorder h,
    exists_reorder h fun i => rowBoxBound D.matrix c r ≤ (1 + s) * leverage D.matrix (X i)]

theorem covarianceCheck_reorder (h : Function.Injective σ) (X : Mat n p Rat) (U : Mat p p Rat)
    (k : Rat) : covarianceCheck (fun i => X (σ i)) U k = covarianceCheck X U k := by
  rw [covarianceCheck, covarianceError, gram_reorder h, covarianceCheck, covarianceError]

/-- The query against the reordered rows: each cross enclosure moves with its row. -/
def RowQuery.reorder (σ : Fin n → Fin n) (Q : RowQuery n) : RowQuery n :=
  ⟨Q.value, fun i => Q.cross (σ i)⟩

/-- **Support decision, fixed factor.** All three outcomes are unchanged, `unresolved` included. -/
theorem support_reorder (h : Function.Injective σ) (X : Mat n p Rat) (U : Mat p p Rat) (k s : Rat)
    (Q : RowQuery n) : support (fun i => X (σ i)) U k s (Q.reorder σ) = support X U k s Q := by
  have within := exists_reorder h fun i =>
    rowWithin k (1+s) Q.value (Q.cross i) (factorCovariance U (X i) (X i))
  have beyond := forall_reorder h fun i =>
    rowBeyond k (1+s) Q.value (Q.cross i) (factorCovariance U (X i) (X i))
  simp only [support, RowQuery.reorder, covarianceCheck_reorder h, Fin.getElem_fin,
    Vector.getElem_ofFn, Fin.eta, within, beyond]

/-- The same decision with the factor values computed from the reordered rows. -/
theorem support_exact_reorder (h : Function.Injective σ) (X : Mat n p Rat) (U : Mat p p Rat)
    (k s : Rat) (q : Vec p Rat) :
    support (fun i => X (σ i)) U k s (.exact (fun i => X (σ i)) U q) =
      support X U k s (.exact X U q) :=
  support_reorder h X U k s (.exact X U q)

section Refactored
variable {R : Type} [CommRing R] [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]
variable [DecidableLE R]

theorem maxLeverage_reorder (h : Function.Injective σ) (e : Embedding R) (X : Mat n p Rat)
    (B : Mat p p R) : maxLeverage e (fun i => X (σ i)) B = maxLeverage e X B := by
  have same (k : R) (hk : 0 ≤ k) : maxLeverage e (fun i => X (σ i)) B ≤ k ↔ maxLeverage e X B ≤ k := by
    rw [maxLeverage, maxLeverage, largest_le_iff _ hk, largest_le_iff _ hk]
    exact forall_reorder h fun i => leverage B (liftM e.cast X i) ≤ k
  exact le_antisymm ((same _ (largest_nonneg _)).mpr (le_refl _))
    ((same _ (largest_nonneg _)).mp (le_refl _))

/-- **Support decision, any factor.** A factor computed again from the reordered rows, with its own
error bound and enclosures, can leave a query unresolved but never reverses its decision. -/
theorem support_reorder_agree (h : Function.Injective σ) (e : Embedding R) (X : Mat n p Rat)
    (U U' : Mat p p Rat) (k k' s : Rat) (Q Q' : RowQuery n) (q : Vec p R) (holds : Q.Holds e X U q)
    (holds' : Q'.Holds e (fun i => X (σ i)) U' q) (hQ : support X U k s Q ≠ .unresolved)
    (hQ' : support (fun i => X (σ i)) U' k' s Q' ≠ .unresolved) :
    support (fun i => X (σ i)) U' k' s Q' = support X U k s Q := by
  obtain ⟨B, inv⟩ := support_inverse e X U k s Q hQ
  have first := support_sound e X U k s Q q holds inv
  have second := support_sound e _ U' k' s Q' q holds'
    ((rightInverse_reorder h (liftM e.cast X) _).mpr inv)
  rw [maxLeverage_reorder h] at second
  generalize support X U k s Q = a at *
  generalize support (fun i => X (σ i)) U' k' s Q' = b at *
  cases a <;> cases b <;> first
    | rfl
    | exact absurd rfl hQ
    | exact absurd rfl hQ'
    | exact absurd (first.1 rfl) (not_le.mpr (second.2 rfl))
    | exact absurd (second.1 rfl) (not_le.mpr (first.2 rfl))

end Refactored
end Spike.Linear
