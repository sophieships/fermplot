import Rounding

/-! Kernel replay of one production D bound.

`replay_determinant.py` appends one literal `Request` and `Receipt` for each captured call.
The kernel decides `Receipt.accepts`, and `Receipt.replay` turns `true` into the exact value
`dFraction` returns, its binary64 rounding and the bound against every competitor. The integer
inverse is an untrusted witness. -/

namespace Planner

open Matrix Finset Spike.Linear

/-- The `design` and `pool` arguments of `certificates.efficiency`, in the received order.
Each binary64 entry equals its integer divided by `2 ^ scale`. -/
structure Request where
  columns : ℕ
  existing : ℕ
  centers : ℕ
  scale : ℕ
  design : List (List ℤ)
  pool : List (List ℤ)
  deriving DecidableEq

/-- The returned counts and D bound, with a copy of the request they answer. -/
structure Receipt where
  request : Request
  fixedCount : ℕ
  addedCount : ℕ
  poolSize : ℕ
  bound : ℚ

section Scaling

variable {m f ι : Type*} [Fintype m] [Fintype f] [Fintype ι] {p : ℕ}

theorem integerLimit_smul [Nonempty ι] {c : ℤ} (hc : 0 < c) (G H : Matrix (Fin p) (Fin p) ℤ)
    (X : Matrix ι (Fin p) ℤ) (k : ℤ) : integerLimit (c • G) H X k = c * integerLimit G H X k := by
  have h := apply_sup'_eq_sup'_comp (univ_nonempty (α := ι)) (f := fun x ↦ ∑ j, (X * G) x j * X x j)
    (c * ·) fun a b ↦ mul_max_of_nonneg a b hc.le
  simp only [Function.comp_def] at h
  simp only [integerLimit, Matrix.mul_smul, Matrix.smul_apply, smul_eq_mul, mul_assoc,
    ← mul_sum, ← h, mul_add]
  ring

theorem dRatio_smul [Nonempty ι] {c : ℤ} (hc : 0 < c) (G H : Matrix (Fin p) (Fin p) ℤ) (d : ℤ)
    (X : Matrix ι (Fin p) ℤ) (k : ℤ) : dRatio (c • G) H (c * d) X k = dRatio G H d X k := by
  rw [dRatio, dRatio, integerLimit_smul hc, mul_left_comm, Int.cast_mul, Int.cast_mul c]
  exact mul_div_mul_left _ _ (by exact_mod_cast hc.ne')

/-- Any positive multiple of the inverse gives the value `dFraction` computes by elimination. -/
theorem dFraction_eq [Nonempty ι] {D : Matrix m (Fin p) ℤ} (F : Matrix f (Fin p) ℤ)
    (X : Matrix ι (Fin p) ℤ) (k : ℤ) {G : Matrix (Fin p) (Fin p) ℤ} {d : ℤ} (hd : 0 < d)
    (hG : Dᵀ * D * G = d • 1) : dFraction D F X k = some (dRatio G (Fᵀ * F) d X k) := by
  have hA := gram_posDef D hd hG
  obtain ⟨b, hb⟩ : ∃ b, dFraction D F X k = some b := by
    simp only [dFraction, adjugate_complete hA, Option.map_some, Option.some.injEq, exists_eq']
  obtain ⟨G', d', hd', hG', rfl⟩ := dFraction_spec hb
  have cast {G : Matrix (Fin p) (Fin p) ℤ} {d : ℤ} (h : Dᵀ * D * G = d • 1) :
      real G = (d : ℝ) • (real (Dᵀ * D))⁻¹ := by
    refine eq_smul_inv hA ?_
    rw [← real_mul, h]
    ext i j
    simp only [map_apply, Matrix.smul_apply, Matrix.one_apply, smul_eq_mul]
    split_ifs <;> simp
  have h : d' • G = d • G' := by
    have h : (d' : ℝ) • real G = (d : ℝ) • real G' := by rw [cast hG, cast hG', smul_comm]
    ext i j
    have := congrFun (congrFun h i) j
    simp only [Matrix.smul_apply, map_apply, smul_eq_mul] at this ⊢
    exact_mod_cast this
  rw [hb, ← dRatio_smul hd' G, h, mul_comm d' d, dRatio_smul hd]

end Scaling

section Rounding

/-- The next binary64 value above a nonnegative one. `down64` checks the result. -/
def up (r : ℚ) : ℚ :=
  r + binary64Step (if r = 0 then 0 else r.num.natAbs.log2 + 1022 - r.den.log2)

/-- Decides `Down`. Two finite values are neighbors when their midpoint rounds to one of them. -/
def down64 (exact r : ℚ) : Bool :=
  decide (r ≤ exact) && nearest64 exact r ||
    decide (exact < up r) && decide (r < up r) && nearest64 exact (up r) && nearest64 r r &&
      (nearest64 ((r + up r) / 2) r || nearest64 ((r + up r) / 2) (up r))

theorem down64_sound {exact r : ℚ} (h : down64 exact r) : Down exact r := by
  have habs (x : ℚ) : x.abs = |x| := by
    rcases le_total 0 x with h | h
    · rw [Rat.abs_of_nonneg h, abs_of_nonneg h]
    · rw [Rat.abs_of_nonpos h, abs_of_nonpos h]
  simp only [down64, Bool.or_eq_true, Bool.and_eq_true, decide_eq_true_eq] at h
  generalize up r = y at h
  rcases h with ⟨hle, hr⟩ | ⟨⟨⟨⟨hlt, hry⟩, hy⟩, hf⟩, hmid⟩
  · exact ⟨r, nearest64_rounds _ _ hr, by rw [ite_eq_right hle.not_gt]⟩
  · refine ⟨y, nearest64_rounds _ _ hy, ?_⟩
    rw [ite_eq_left hlt]
    refine ⟨⟨(nearest64_rounds _ _ hf).finite, hry⟩, fun z ⟨hz, hzy⟩ ↦ not_lt.mp fun hrz ↦ ?_⟩
    have hin : |(r + y) / 2 - z| < (y - r) / 2 := abs_lt.mpr ⟨by linarith, by linarith⟩
    rcases hmid with h | h <;> have h := (nearest64_rounds _ _ h).nearest z hz
    · rw [habs, habs, abs_of_nonneg (by linarith)] at h
      linarith
    · rw [habs, habs, abs_of_nonpos (by linarith)] at h
      linarith

theorem Down.unique {exact a b : ℚ} (ha : Down exact a) (hb : Down exact b) : a = b := by
  obtain ⟨y, hy, ha⟩ := ha
  obtain ⟨z, hz, hb⟩ := hb
  obtain rfl := hy.unique hz
  split_ifs at ha hb
  · exact ha.unique hb
  · exact ha.trans hb.symm

end Rounding

namespace Request

variable (Q : Request)

/-- Integer rows as a matrix. `WellFormed` rules out short and long rows. -/
def matrix (rows : List (List ℤ)) : Matrix (Fin rows.length) (Fin Q.columns) ℤ :=
  fun i j ↦ rows[i].getD j 0

/-- Prior rows come first and reserved centers last. Both stay fixed for every competitor. -/
def Fixed (i : Fin Q.design.length) : Prop :=
  i < Q.existing ∨ Q.design.length ≤ i + Q.centers

instance : DecidablePred Q.Fixed := fun _ ↦ inferInstanceAs (Decidable (_ ∨ _))

abbrev D := Q.matrix Q.design
abbrev X := Q.matrix Q.pool
abbrev F : Matrix {i // Q.Fixed i} (Fin Q.columns) ℤ := Q.D.submatrix Subtype.val id

/-- The number of free runs. -/
abbrev k : ℕ := Fintype.card {i // ¬ Q.Fixed i}

/-- Every row is complete, and every free run is a pool row. -/
def WellFormed : Prop :=
  0 < Q.columns ∧ 0 < Q.pool.length ∧ (∀ r ∈ Q.design ++ Q.pool, r.length = Q.columns) ∧
    ∀ i, ¬ Q.Fixed i → Q.design[i] ∈ Q.pool

instance : Decidable Q.WellFormed := by unfold WellFormed; infer_instance

/-- The binary64 model rows as reals. -/
noncomputable def value {a : Type*} (R : Matrix a (Fin Q.columns) ℤ) :
    Matrix a (Fin Q.columns) ℝ := ((2 : ℝ) ^ Q.scale)⁻¹ • real R

/-- What `dFraction` returns for the request, or `none` for an empty pool. -/
def fraction : Option ℚ :=
  if h : 0 < Q.pool.length then
    haveI : Nonempty (Fin Q.pool.length) := ⟨⟨0, h⟩⟩
    dFraction Q.D Q.F Q.X Q.k
  else none

/-- The same value from a witness for the inverse. -/
def ratio (G : List (List ℤ)) (d : ℤ) : ℚ :=
  if h : 0 < Q.pool.length then
    haveI : Nonempty (Fin Q.pool.length) := ⟨⟨0, h⟩⟩
    dRatio (fun i j : Fin Q.columns ↦ (G.getD i []).getD j 0) (Q.Fᵀ * Q.F) d Q.X Q.k
  else 0

/-- The reported bound is valid against the fixed rows plus any pool weights of total at
most `k`, over the reals. -/
def Bounds (r : ℚ) : Prop :=
  0 ≤ r ∧ r ≤ 1 ∧ ∀ w : Fin Q.pool.length → ℝ, (∀ i, 0 ≤ w i) → ∑ i, w i ≤ Q.k →
    0 < (competitor ((Q.value Q.F)ᵀ * Q.value Q.F) (Q.value Q.X) w).det →
    (r : ℝ) ≤ dEfficiency ((Q.value Q.D)ᵀ * Q.value Q.D)
      (competitor ((Q.value Q.F)ᵀ * Q.value Q.F) (Q.value Q.X) w)

end Request

namespace Receipt

variable {Q : Request} {R : Receipt}

/-- Decides one receipt against the request, given `(DᵀD) G = d I` as an untrusted witness. -/
def accepts (Q : Request) (R : Receipt) (G : List (List ℤ)) (d : ℤ) : Bool :=
  decide (R.request = Q) && decide Q.WellFormed &&
    decide (R.fixedCount = Q.existing + Q.centers ∧ R.addedCount = Q.k ∧
      R.fixedCount + R.addedCount = Q.design.length ∧ R.poolSize = Q.pool.length) &&
    decide (0 < d) &&
    decide (∀ i j : Fin Q.columns, ∑ l : Fin Q.columns,
      (∑ m, Q.D m i * Q.D m l) * (G.getD l []).getD j 0 = if i = j then d else 0) &&
    down64 (Q.ratio G d) R.bound

theorem accepts_sound {G : List (List ℤ)} {d : ℤ} (h : accepts Q R G d = true) :
    R.request = Q ∧ R.fixedCount = Fintype.card {i // Q.Fixed i} ∧ R.addedCount = Q.k ∧
      R.poolSize = Q.pool.length ∧ Q.fraction = some (Q.ratio G d) ∧
      Down (Q.ratio G d) R.bound ∧ Q.Bounds R.bound := by
  simp only [accepts, Bool.and_eq_true, decide_eq_true_eq] at h
  obtain ⟨⟨⟨⟨⟨hQ, hp, hN, -, hfree⟩, hf, ha, hn, hs⟩, hd⟩, hG⟩, hr⟩ := h
  have : Nonempty (Fin Q.pool.length) := ⟨⟨0, hN⟩⟩
  have : NeZero Q.columns := ⟨hp.ne'⟩
  let W : Matrix (Fin Q.columns) (Fin Q.columns) ℤ := fun i j ↦ (G.getD i []).getD j 0
  have hW : Q.Dᵀ * Q.D * W = d • 1 := by
    ext i j
    simp only [W, Matrix.smul_apply, Matrix.one_apply, smul_eq_mul, mul_ite, mul_one, mul_zero]
    exact hG i j
  have hb : dFraction Q.D Q.F Q.X Q.k = some (Q.ratio G d) := by
    rw [dFraction_eq Q.F Q.X Q.k hd hW, Request.ratio, dite_eq_left hN]
  have hdown := down64_sound hr
  have hcard := Fintype.card_subtype_compl Q.Fixed
  have hle := Fintype.card_subtype_le Q.Fixed
  rw [Fintype.card_fin] at hcard hle
  refine ⟨hQ, by simp only [Request.k] at ha; omega, ha, hs,
    by rw [Request.fraction, dite_eq_left hN]; exact hb, hdown, ?_⟩
  choose c hc using fun i hi ↦ List.mem_iff_get.mp (hfree i hi)
  have hs0 : (0 : ℝ) < 2 ^ Q.scale := by positivity
  have hv {a : Type} (R : Matrix a (Fin Q.columns) ℤ) :
      real R = (2 : ℝ) ^ Q.scale • Q.value R := (smul_inv_smul₀ hs0.ne' _).symm
  refine reported_bound hs0 (hv _) (hv _) (hv _) (fun i : {i // ¬ Q.Fixed i} ↦ c i.1 i.2)
    (Equiv.sumCompl Q.Fixed).symm ?_ hb hdown
  ext i j
  obtain ⟨s, rfl⟩ := (Equiv.sumCompl Q.Fixed).surjective i
  rw [submatrix_apply, Equiv.symm_apply_apply]
  rcases s with i | i
  · rfl
  · exact congrArg (·.getD j 0) (hc i.1 i.2).symm

/-- The statement proved for each captured call, with the exact fraction `b` written out. -/
theorem replay {G : List (List ℤ)} {d : ℤ} {b : ℚ} (h : accepts Q R G d = true)
    (hb : Q.ratio G d = b) : Q.fraction = some b ∧ Down b R.bound ∧ Q.Bounds R.bound :=
  hb ▸ (accepts_sound h).2.2.2.2

/-- A request has at most one accepted value, whatever witness is supplied. -/
theorem bound_unique {S : Receipt} {G H : List (List ℤ)} {d e : ℤ}
    (hR : accepts Q R G d = true) (hS : accepts Q S H e = true) : R.bound = S.bound := by
  obtain ⟨ha, hra, -⟩ := replay hR rfl
  obtain ⟨hb, hrb, -⟩ := replay hS rfl
  exact hra.unique (Option.some.inj (hb.symm.trans ha) ▸ hrb)

/-- No witness gets a bound accepted for a request that elimination rejects. -/
theorem singular_rejected (h : Q.fraction = none) (G : List (List ℤ)) (d : ℤ) :
    accepts Q R G d = false := by
  by_contra hne
  have hb := (replay ((Bool.not_eq_false _).mp hne) rfl).1
  simp [h] at hb

end Receipt

#print axioms Receipt.replay
#print axioms Receipt.bound_unique
#print axioms Receipt.singular_rejected

end Planner
