import Linear

open Lean.Grind Std
namespace Spike.Linear

variable {n p : Nat} {R : Type} [CommRing R]

def matmul {m : Nat} (A : Mat n m R) (B : Mat m p R) : Mat n p R := fun i j => dot (A i) (tr B j)

theorem matmul_action {m : Nat} (A : Mat n m R) (B : Mat m p R) (z : Vec p R) :
    mv (matmul A B) z = mv A (mv B z) := by
  funext i
  change _ = dot (A i) (mv B z)
  rw [adjoint]
  change dot _ z = dot _ z
  congr 1
  funext j
  exact dot_comm _ _

section Norm
variable [LE R] [DecidableLE R]

def abs (x : R) : R := if 0 ≤ x then x else -x

/-- Sum of absolute entries in each row. -/
def rowSums (E : Mat n p R) : Vec n R := fun i => total fun j => abs (E i j)

/-- The largest entry, or zero when none is positive. -/
def largest : {k : Nat} → Vec k R → R
  | 0, _ => 0
  | _+1, f => if f 0 ≤ largest (fun i => f i.succ) then largest (fun i => f i.succ) else f 0

/-- The maximum absolute row sum `‖E‖∞`. -/
def rowNorm (E : Mat n p R) : R := largest (rowSums E)

/-- Exact rescaling and exact casts commute with the row sum norm. -/
theorem rowNorm_map {S : Type} [CommRing S] [LE S] [DecidableLE S] (f : S → R) (zero : f 0 = 0)
    (add : ∀ a b, f (a + b) = f a + f b) (neg : ∀ a, f (-a) = -f a)
    (order : ∀ a b, f a ≤ f b ↔ a ≤ b) (E : Mat n p S) :
    rowNorm (fun i j => f (E i j)) = f (rowNorm E) := by
  have cast_abs (a : S) : abs (f a) = f (abs a) := by
    have sign := order 0 a
    rw [zero] at sign
    by_cases h : 0 ≤ a <;> simp [abs, sign, h, neg]
  have cast_total {k : Nat} (x : Vec k S) : total (fun i => f (x i)) = f (total x) := by
    induction k with
    | zero => exact zero.symm
    | succ k ih => simp only [total, ih, add]
  have cast_peak {k : Nat} (x : Vec k S) : largest (fun i => f (x i)) = f (largest x) := by
    induction k with
    | zero => exact zero.symm
    | succ k ih =>
      simp only [largest, ih, order]
      split <;> rfl
  have rows : rowSums (fun i j => f (E i j)) = fun i => f (rowSums E i) := by
    funext i
    simp only [rowSums, cast_abs, cast_total]
  rw [rowNorm, rows, cast_peak, rowNorm]

end Norm

variable [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

theorem square_nonneg (t : R) : 0 ≤ t*t := by
  rcases IsLinearOrder.le_total 0 t with h | h
  · exact OrderedRing.mul_nonneg h h
  · exact OrderedRing.mul_nonneg_of_nonpos_of_nonpos h h

theorem mul_ne_zero {a b : R} (ha : a ≠ 0) (hb : b ≠ 0) : a*b ≠ 0 := by
  intro h
  rcases lt_trichotomy 0 a with pa | pa | pa <;> rcases lt_trichotomy 0 b with pb | pb | pb
  · have := OrderedRing.mul_pos pa pb
    grind
  · exact hb pb.symm
  · have := OrderedRing.mul_pos pa (show 0 < -b by grind)
    grind
  · exact ha pa.symm
  · exact ha pa.symm
  · exact ha pa.symm
  · have := OrderedRing.mul_pos (show 0 < -a by grind) pb
    grind
  · exact hb pb.symm
  · have := OrderedRing.mul_pos_of_neg_of_neg pa pb
    grind

theorem le_of_scaled {a b c : R} (hc : 0 < c) (h : a*c ≤ b*c) : a ≤ b := by
  rcases lt_trichotomy a b with lt | eq | gt
  · exact le_of_lt lt
  · exact le_of_eq eq
  · have := OrderedRing.mul_pos (show 0 < a - b by grind) hc
    grind

theorem total_mono {x y : Vec n R} (h : ∀ i, x i ≤ y i) : total x ≤ total y := by
  induction n with
  | zero => exact le_refl _
  | succ n ih =>
    have := h 0
    have := ih fun i => h i.succ
    simp only [total]
    grind

theorem cauchy (x y : Vec n R) : dot x y * dot x y ≤ dot x x * dot y y := by
  obtain ⟨hx, zx⟩ := squares x
  rcases lt_trichotomy 0 (dot x x) with pos | zero | neg
  · let v : Vec n R := diff (fun i => y i * dot x x) (fun i => x i * dot x y)
    have hv := (squares v).1
    have expand : dot v v = (dot x x * dot y y - dot x y * dot x y) * dot x x := by
      have right (z : Vec n R) : dot v z = dot y z * dot x x - dot x z * dot x y := by
        rw [dot_diff, dot_comm _ z, dot_scale, dot_comm _ z, dot_scale, dot_comm z y, dot_comm z x]
      rw [right, dot_comm y v, dot_comm x v, right, right, dot_comm y x]
      grind
    rw [expand] at hv
    have := le_of_scaled (a := 0) (b := dot x x * dot y y - dot x y * dot x y) pos (by grind)
    grind
  · rw [zx zero.symm, dot_zero, dot_zero]
    grind
  · grind

/-- Fewer equations than unknowns leave a nonzero solution, without dividing. -/
theorem kernel (rows : List (Vec p R)) (few : rows.length < p) :
    ∃ v : Vec p R, (∃ j, v j ≠ 0) ∧ ∀ r ∈ rows, dot r v = 0 := by
  induction p with
  | zero => exact absurd few (Nat.not_lt_zero _)
  | succ p ih =>
    have one : (1 : R) ≠ 0 := fun h => by
      have := OrderedRing.zero_lt_one (R := R)
      grind
    rcases Classical.em (∀ r ∈ rows, r 0 = 0) with none | some
    · refine ⟨unit 0, ⟨0, by simpa [unit] using one⟩, fun r hr => ?_⟩
      rw [dot_comm, dot_unit, none r hr]
    · have ⟨r, hr, pivot⟩ : ∃ r ∈ rows, r 0 ≠ 0 := by
        rcases Classical.em (∃ r ∈ rows, r 0 ≠ 0) with h | h
        · exact h
        · exact absurd (fun r hr => Classical.byContradiction fun hz => h ⟨r, hr, hz⟩) some
      obtain ⟨above, below, rfl⟩ := List.append_of_mem hr
      let reduce (s : Vec (p+1) R) : Vec p R :=
        diff (fun j => s j.succ * r 0) (fun j => r j.succ * s 0)
      obtain ⟨v, ⟨j, hj⟩, solves⟩ := ih ((above ++ below).map reduce) (by simp at *; omega)
      let tail (s : Vec (p+1) R) := dot (fun j => s j.succ) v
      let w : Vec (p+1) R := Fin.cases (-tail r) fun j => v j * r 0
      have value (s : Vec (p+1) R) : dot s w = tail s * r 0 - s 0 * tail r := by
        have rest : dot (fun j => s j.succ) (fun j => v j * r 0) = tail s * r 0 := dot_scale _ _ _
        change s 0 * (-tail r) + dot (fun j => s j.succ) (fun j => v j * r 0) = _
        rw [rest]
        grind
      refine ⟨w, ⟨j.succ, mul_ne_zero hj pivot⟩, fun s hs => ?_⟩
      rw [value]
      rcases List.mem_append.mp hs with h | h
      · have := solves _ (List.mem_map_of_mem (List.mem_append_left below h))
        simp only [reduce] at this
        rw [dot_diff, dot_comm _ v, dot_scale, dot_comm _ v, dot_scale, dot_comm v, dot_comm v] at this
        grind
      · rcases List.mem_cons.mp h with rfl | h
        · grind
        · have := solves _ (List.mem_map_of_mem (List.mem_append_right above h))
          simp only [reduce] at this
          rw [dot_diff, dot_comm _ v, dot_scale, dot_comm _ v, dot_scale, dot_comm v, dot_comm v] at this
          grind

/-- An injective square matrix reaches a nonzero multiple of every target. Over a field this is
surjectivity. -/
theorem reaches (U : Mat p p R) (inj : ∀ v, (mv U v = fun _ => 0) → v = fun _ => 0) (b : Vec p R) :
    ∃ s v, s ≠ 0 ∧ mv U v = fun i => b i * s := by
  let row (i : Fin p) : Vec (p+1) R := Fin.cases (-b i) (U i)
  obtain ⟨v, ⟨j, hj⟩, solves⟩ := kernel (List.ofFn row) (by simp)
  have hv : mv U (fun j => v j.succ) = fun i => b i * v 0 := by
    funext i
    have : -b i * v 0 + mv U (fun j => v j.succ) i = 0 := solves _ (List.mem_ofFn.mpr ⟨i, rfl⟩)
    grind
  refine ⟨v 0, _, fun h => hj ?_, hv⟩
  have := inj _ (by rw [hv, h]; funext i; grind)
  cases j using Fin.cases with
  | zero => exact h
  | succ k => exact congrFun this k

section Norm
variable [DecidableLE R]

theorem abs_bounds (x : R) : -abs x ≤ x ∧ x ≤ abs x := by
  unfold abs
  split <;> grind

theorem largest_nonneg (f : Vec n R) : 0 ≤ largest f := by
  induction n with
  | zero => exact le_refl _
  | succ n ih =>
    have := ih fun i => f i.succ
    simp only [largest]
    split <;> grind

theorem largest_le_iff (f : Vec n R) {k : R} (hk : 0 ≤ k) : largest f ≤ k ↔ ∀ i, f i ≤ k := by
  induction n with
  | zero => exact ⟨fun _ i => i.elim0, fun _ => hk⟩
  | succ n ih =>
    have ih := ih fun i => f i.succ
    simp only [largest]
    constructor
    · intro h i
      cases i using Fin.cases with
      | zero => split at h <;> grind
      | succ j => exact ih.mp (by split at h <;> grind) j
    · intro h
      have := h 0
      have := ih.mpr fun j => h j.succ
      split <;> assumption

theorem rowNorm_nonneg (E : Mat n p R) : 0 ≤ rowNorm E := largest_nonneg _

theorem rowNorm_le_iff (E : Mat n p R) {k : R} (hk : 0 ≤ k) :
    rowNorm E ≤ k ↔ ∀ i, rowSums E i ≤ k := largest_le_iff _ hk

theorem rowSums_le_rowNorm (E : Mat n p R) (i : Fin n) : rowSums E i ≤ rowNorm E :=
  (rowNorm_le_iff E (rowNorm_nonneg E)).mp (le_refl _) i

omit [DecidableLE R] in
private theorem young (e a z : Vec p R) (x : R) (h : ∀ j, -a j ≤ e j ∧ e j ≤ a j) :
    2 * (x * dot e z) ≤ x*x * total a + dot a fun j => z j * z j := by
  induction p with
  | zero => simp only [dot, total]; grind
  | succ p ih =>
    have := ih (fun j => e j.succ) (fun j => a j.succ) (fun j => z j.succ) fun j => h j.succ
    have := h 0
    have := OrderedRing.mul_nonneg (show 0 ≤ a 0 - e 0 by grind) (square_nonneg (x + z 0))
    have := OrderedRing.mul_nonneg (show 0 ≤ a 0 + e 0 by grind) (square_nonneg (x - z 0))
    simp only [dot, total] at *
    grind

/-- A row sum bound controls the bilinear form of a symmetric matrix. This is the part of
Gershgorin's theorem the covariance check uses. -/
theorem rowSums_bilinear (E : Mat p p R) (sym : ∀ i j, E i j = E j i) {k : R}
    (h : ∀ i, rowSums E i ≤ k) (w z : Vec p R) :
    2 * dot w (mv E z) ≤ k * (dot w w + dot z z) := by
  let A : Mat p p R := fun i j => abs (E i j)
  have weigh (x : Vec p R) : dot (fun i => x i * x i) (rowSums E) ≤ k * dot x x := by
    have := total_mono (x := fun i => x i * x i * rowSums E i) (y := fun i => k * (x i * x i)) fun i => by
      have := OrderedRing.mul_nonneg (square_nonneg (x i)) (show 0 ≤ k - rowSums E i by grind [h i])
      grind
    have eq : total (fun i => k * (x i * x i)) = k * dot x x := by
      have := dot_scale x x k
      rw [CommSemiring.mul_comm k, ← this]
      unfold dot
      congr 1
      funext i
      grind
    rwa [eq] at this
  have split_sum (x y : Vec p R) : total (fun i => x i + y i) = total x + total y := by
    have := dot_diff x (fun i => -y i) (fun _ => 1)
    have neg := dot_diff (fun _ => 0) y (fun _ : Fin p => (1 : R))
    rw [dot_zero] at neg
    simp only [dot, diff, Semiring.mul_one] at this neg
    have e₁ : (fun i => x i - -y i) = fun i => x i + y i := by funext i; grind
    have e₂ : (fun i => 0 - y i) = fun i => -y i := by funext i; grind
    rw [e₁] at this
    rw [e₂] at neg
    grind
  have double (x : Vec p R) : 2 * total x = total fun i => 2 * x i := by
    have := split_sum x x
    have e₁ : (fun i => x i + x i) = fun i => 2 * x i := by funext i; grind
    rw [e₁] at this
    grind
  have swap : total (fun i => dot (A i) fun j => z j * z j) = dot (fun i => z i * z i) (rowSums E) := by
    have one : total (mv A fun j => z j * z j) = dot (fun _ => 1) (mv A fun j => z j * z j) := by
      simp only [dot, Semiring.one_mul]
    change total (mv A _) = _
    rw [one, adjoint, dot_comm]
    congr 1
    funext i
    simp only [mv, dot, tr, Semiring.mul_one, rowSums, A, sym _ i]
  have rows := total_mono fun i => young (E i) (A i) z (w i) fun j => abs_bounds (E i j)
  rw [split_sum, swap, ← double] at rows
  have hw := weigh w
  have hz := weigh z
  change 2 * dot w (mv E z) ≤ dot (fun i => w i * w i) (rowSums E) + _ at rows
  grind

end Norm

end Spike.Linear
