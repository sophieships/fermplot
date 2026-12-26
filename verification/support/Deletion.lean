import Linear

open Lean.Grind Std
namespace Support.Deletion

variable {n p : Nat} {R : Type} [Field R]

/-- Retain the original indices. A zero row contributes neither an equation nor information. -/
def remove (X : Mat n p R) (i : Fin n) : Mat n p R :=
  fun j => if j = i then fun _ => 0 else X j

def Deficient (X : Mat n p R) : Prop :=
  ∃ b : Vec p R, b ≠ (fun _ => 0) ∧ mv X b = fun _ => 0

def Inverse (X : Mat n p R) (H : Mat p p R) : Prop :=
  ∀ b, mv (gram X) (mv H b) = b

def trace (H : Mat p p R) := total fun j => H j j

def update (H : Mat p p R) (x : Vec p R) : Mat p p R :=
  let z := mv H x
  fun j k => H j k + z j * z k / (1 - form H x)

def others (X : Mat n p R) (H : Mat p p R) (i : Fin n) :=
  let v := mv (remove X i) (mv H (X i))
  dot v v

private theorem gram_sub (X : Mat n p R) (i : Fin n) (j k : Fin p) :
    gram (remove X i) j k = gram X j k - X i j * X i k := by
  have col (t : Fin p) : tr (remove X i) t =
      diff (tr X t) (fun r => unit i r * X i t) := by
    funext r
    simp only [tr, remove, diff, unit]
    split <;> grind
  unfold gram
  rw [col j, dot_diff, dot_scale_left, dot_unit]
  have zero : tr (remove X i) k i = 0 := by simp [tr, remove]
  rw [zero, dot_comm, col k, dot_diff, dot_scale_left, dot_unit, dot_comm]
  unfold tr
  grind

theorem remove_action (X : Mat n p R) (i : Fin n) (b : Vec p R) (j : Fin p) :
    mv (gram (remove X i)) b j = mv (gram X) b j - X i j * dot (X i) b := by
  have row : gram (remove X i) j = diff (gram X j) (fun k => X i k * X i j) := by
    funext k
    rw [gram_sub, diff, CommSemiring.mul_comm (X i j)]
  unfold mv
  rw [row, dot_diff, dot_scale_left, CommSemiring.mul_comm _ (X i j)]

variable {X : Mat n p R} {H : Mat p p R}

private theorem gram_pair (X : Mat n p R) (a b : Vec p R) :
    dot (mv X a) (mv X b) = dot (mv (gram X) a) b := by
  rw [adjoint, gram_action]

theorem remove_norm_sq (X : Mat n p R) (i : Fin n) (b : Vec p R) :
    dot (mv (remove X i) b) (mv (remove X i) b) =
      dot (mv X b) (mv X b) - dot (X i) b ^ 2 := by
  have sub : mv (gram (remove X i)) b =
      diff (mv (gram X) b) (fun j => X i j * dot (X i) b) := funext (remove_action X i b)
  rw [gram_pair, gram_pair, sub, dot_diff, dot_scale_left, Semiring.pow_two]

theorem Inverse.pair (inv : Inverse X H) (a b : Vec p R) :
    dot a (mv H b) = dot (mv H a) b := by
  calc
    _ = dot (mv X (mv H a)) (mv X (mv H b)) := by rw [gram_pair, inv]
    _ = _ := by rw [dot_comm, gram_pair, inv, dot_comm]

theorem Inverse.left (inv : Inverse X H) (b : Vec p R) :
    mv H (mv (gram X) b) = b := by
  funext j
  rw [← dot_unit j (mv H _), inv.pair, dot_comm, ← gram_pair, dot_comm, gram_pair, inv, dot_unit]

theorem Inverse.full (inv : Inverse X H) : ¬ Deficient X := by
  rintro ⟨b, nz, null⟩
  apply nz
  rw [← inv.left b, gram_action, null]
  funext j
  have zero {a b : Nat} (Y : Mat a b R) : mv Y (fun _ => 0) = fun _ => 0 := by
    funext k
    rw [mv, dot_comm, dot_zero]
  rw [zero, zero]

theorem Inverse.others_eq (inv : Inverse X H) (i : Fin n) :
    others X H i = form H (X i) * (1 - form H (X i)) := by
  simp only [others, remove_norm_sq, gram_pair X, form]
  rw [inv]
  grind

theorem Inverse.off_diagonal (inv : Inverse X H) (i : Fin n) :
    total (fun j => if j = i then 0 else dot (X j) (mv H (X i)) ^ 2) =
      form H (X i) * (1 - form H (X i)) := by
  rw [← inv.others_eq, others]
  dsimp only
  conv => rhs; rw [dot]
  congr 1
  funext j
  by_cases h : j = i
  · simp only [h, mv, remove, ite_true, dot_zero, Semiring.zero_mul]
  · simp only [mv, remove, ite_eq_right h, Semiring.pow_two]

theorem Inverse.update_inverse (inv : Inverse X H) (i : Fin n) (keep : form H (X i) ≠ 1) :
    Inverse (remove X i) (update H (X i)) := by
  intro b
  let x := X i
  let z := mv H x
  let s := dot z b / (1 - form H x)
  have step (a : Vec p R) :
      dot a (mv (update H x) b) = dot a (mv H b) + dot a z * s := by
    have act : mv (update H x) b = fun k => mv H b k + z k * s := by
      funext k
      change dot (fun j => H k j + z k * z j / (1 - form H x)) b = _
      rw [dot_add (H k) (fun j => z k * z j / (1 - form H x))]
      simp only [s, mv, Field.div_eq_mul_inv, dot_scale_left, CommSemiring.mul_comm (z k)]
      grind
    rw [act, ← dot_scale]
    simp only [dot, Semiring.left_distrib, sum_add]
  have cancel : dot z b + dot x z * s = s := by
    change form H x ≠ 1 at keep
    have nz : 1 - form H x ≠ 0 := by grind
    have := Field.mul_inv_cancel nz
    change dot z b + form H x * s = s
    unfold s
    rw [Field.div_eq_mul_inv]
    grind
  funext j
  rw [remove_action, show X i = x from rfl]
  change dot (gram X j) _ - _ * dot x _ = _
  rw [step, step, inv.pair x b, cancel]
  change mv (gram X) (mv H b) j + mv (gram X) (mv H x) j * s - x j * s = _
  rw [inv, inv]
  grind

theorem Inverse.duplicate (inv : Inverse X H) {i j : Fin n}
    (distinct : j ≠ i) (same : X j = X i) : ¬ Deficient (remove X i) := by
  rintro ⟨b, nz, null⟩
  refine inv.full ⟨b, nz, ?_⟩
  have eq (r : Fin n) (hr : r ≠ i) : dot (X r) b = 0 := by
    simpa only [mv, remove, ite_eq_right hr] using congrFun null r
  funext r
  by_cases hr : r = i
  · rw [hr, mv, ← same, eq j distinct]
  · exact eq r hr

theorem trace_update (H : Mat p p R) (x : Vec p R) :
    trace (update H x) = trace H + dot (mv H x) (mv H x) / (1 - form H x) := by
  simp only [trace, update, Field.div_eq_mul_inv, sum_add]
  rw [total_scale (fun j => mv H x j * mv H x j)]
  rfl

theorem Inverse.fast (inv : Inverse X H) (i : Fin n) (nonzero : others X H i ≠ 0) :
    let x := X i
    let z := mv H x
    let h := form H x
    let o := others X H i
    let K := update H x
    Inverse (remove X i) K ∧
      (∀ t, K t t = H t t + h * z t ^ 2 / o) ∧
      trace K * o = trace H * o + h * dot z z := by
  have eq := inv.others_eq i
  have keep : form H (X i) ≠ 1 := by grind
  have nz : 1 - form H (X i) ≠ 0 := by grind
  have cancel := Field.mul_inv_cancel nz
  refine ⟨inv.update_inverse i keep, fun t => ?_, ?_⟩
  · simp only [update, Semiring.pow_two, Field.div_eq_mul_inv]
    have := Field.mul_inv_cancel nonzero
    grind
  · rw [trace_update, Field.div_eq_mul_inv]
    grind

/-- Identify the planner's operands when U = XW and H = WWᵀ hold exactly. -/
theorem factor_terms (X : Mat n p R) (W : Mat p p R) (i : Fin n) :
    let U := matmul X W
    let A := matmul W (tr W)
    mv A (X i) = mv W (U i) ∧
      (∀ j, dot (X j) (mv A (X i)) = dot (U i) (U j)) ∧
      (∀ t, A t t = dot (W t) (W t)) ∧ trace A = frobeniusSq W := by
  have col (j : Fin n) : mv (tr W) (X j) = matmul X W j := by
    funext t
    exact dot_comm _ _
  refine ⟨?_, fun j => ?_, fun t => rfl, rfl⟩
  · rw [matmul_action, col]
  · rw [matmul_action, adjoint, col, col, dot_comm]

private theorem sum_leverage (inv : Inverse X H) :
    total (fun i => form H (X i)) = total (fun _ : Fin p => (1 : R)) := by
  change total (fun i => total fun j => X i j * mv H (X i) j) = _
  rw [sum_swap (fun i j => X i j * mv H (X i) j)]
  congr 1
  funext j
  have col : (fun i => mv H (X i) j) = mv X (mv H (unit j)) := by
    funext i
    change mv H (X i) j = dot (X i) (mv H (unit j))
    rw [inv.pair, dot_comm, dot_unit]
  change dot (tr X j) (fun i => mv H (X i) j) = 1
  rw [col]
  change mv (tr X) (mv X (mv H (unit j))) j = 1
  rw [← gram_action, inv]
  simp [unit]

variable [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

private theorem square_nonneg (a : R) : 0 ≤ a ^ 2 := by
  rw [Semiring.pow_two]
  rcases IsLinearOrder.le_total 0 a with h | h
  · exact OrderedRing.mul_nonneg h h
  · exact OrderedRing.mul_nonneg_of_nonpos_of_nonpos h h

theorem remove_norm_le (X : Mat n p R) (i : Fin n) (b : Vec p R) :
    dot (mv (remove X i) b) (mv (remove X i) b) ≤ dot (mv X b) (mv X b) := by
  rw [remove_norm_sq]
  have := square_nonneg (dot (X i) b)
  grind

/-- The extremal property of a largest singular value, when attained over the field. -/
structure LargestSingular (X : Mat n p R) (s : R) : Prop where
  nonneg : 0 ≤ s
  bound : ∀ b, dot b b = 1 → dot (mv X b) (mv X b) ≤ s ^ 2
  attained : ∃ b, dot b b = 1 ∧ dot (mv X b) (mv X b) = s ^ 2

attribute [local instance] Semiring.natCast

def cutoff (n p : Nat) (s ε : R) := s * (max n p : Nat) * ε

theorem cutoff_le {s t ε : R} {i : Fin n} (full : LargestSingular X s)
    (lost : LargestSingular (remove X i) t) (eps : 0 ≤ ε) :
    cutoff (n - 1) p t ε ≤ cutoff n p s ε := by
  obtain ⟨b, norm, eq⟩ := lost.attained
  have sq := le_trans (remove_norm_le X i b) (full.bound b norm)
  rw [eq] at sq
  have h : t ≤ s := by
    have := full.nonneg
    apply Classical.byContradiction
    intro gt
    have := OrderedRing.mul_pos (show 0 < t - s by grind) (show 0 < t + s by grind)
    grind
  have size := OrderedRing.natCast_le_natCast_of_le (R := R) (max (n - 1) p) (max n p) (by omega)
  exact OrderedRing.mul_le_mul_of_nonneg_right (le_trans
    (OrderedRing.mul_le_mul_of_nonneg_right h OrderedRing.natCast_nonneg)
    (OrderedRing.mul_le_mul_of_nonneg_left size full.nonneg)) eps

theorem Inverse.loss_iff (inv : Inverse X H) (i : Fin n) :
    Deficient (remove X i) ↔ form H (X i) = 1 := by
  constructor
  · intro loss
    exact Classical.byContradiction fun keep => (inv.update_inverse i keep).full loss
  · intro h
    have zero := inv.others_eq i
    rw [h] at zero
    refine ⟨mv H (X i), ?_, (squares _).2 (show others X H i = 0 by grind)⟩
    intro hz
    rw [form, hz, dot_comm, dot_zero] at h
    grind

theorem Inverse.duplicate_inverse (inv : Inverse X H) {i j : Fin n}
    (distinct : j ≠ i) (same : X j = X i) :
    Inverse (remove X i) (update H (X i)) ∧ Inverse (remove X j) (update H (X i)) := by
  have keep : form H (X i) ≠ 1 := fun h =>
    inv.duplicate distinct same ((inv.loss_iff i).mpr h)
  refine ⟨inv.update_inverse i keep, ?_⟩
  rw [← same]
  exact inv.update_inverse j (same.symm ▸ keep)

theorem Inverse.others_zero (inv : Inverse X H) (i : Fin n) :
    others X H i = 0 ↔ Deficient (remove X i) ∨ X i = (fun _ => 0) := by
  rw [inv.loss_iff, inv.others_eq]
  constructor
  · intro h
    by_cases one : form H (X i) = 1
    · exact .inl one
    have hz : form H (X i) = 0 := by grind
    have norm : dot (mv X (mv H (X i))) (mv X (mv H (X i))) = 0 := by
      rw [gram_pair, inv]
      exact hz
    right
    rw [← inv (X i), gram_action, (squares _).2 norm]
    funext j
    rw [mv, dot_comm, dot_zero]
  · rintro (one | zero)
    · rw [one]
      grind
    · rw [zero, form, dot_zero]
      grind

theorem Inverse.trace_bound (inv : Inverse X H) (b : Vec p R) :
    dot b b ≤ trace H * dot (mv X b) (mv X b) := by
  have point (j : Fin p) : b j * b j ≤ H j j * dot (mv X b) (mv X b) := by
    have h := cauchy (mv X (mv H (unit j))) (mv X b)
    have diag : mv H (unit j) j = H j j := by rw [mv, dot_comm, dot_unit]
    rw [gram_pair, inv, dot_unit, gram_pair, inv, dot_unit, diag] at h
    exact h
  have h := total_mono point
  rw [total_scale (fun j => H j j)] at h
  exact h

/-- The scaled trace test bounds every nonzero direction of the remaining design. -/
theorem Inverse.clear (inv : Inverse X H) (i : Fin n) (τ : R)
    (test : τ ^ 2 * (trace H * others X H i +
      form H (X i) * dot (mv H (X i)) (mv H (X i))) < others X H i)
    (b : Vec p R) (nz : b ≠ (fun _ => 0)) :
    τ ^ 2 * dot b b < dot (mv (remove X i) b) (mv (remove X i) b) := by
  have sq := square_nonneg τ
  have pos : 0 < others X H i := by
    have nonneg : 0 ≤ others X H i := (squares _).1
    have h : 0 ≤ form H (X i) := by
      have hn := (squares (mv X (mv H (X i)))).1
      rw [gram_pair, inv] at hn
      exact hn
    by_cases z : others X H i = 0
    · rw [z, Semiring.mul_zero, AddCommMonoid.zero_add] at test
      exact absurd (OrderedRing.mul_nonneg sq (OrderedRing.mul_nonneg h (squares (mv H (X i))).1))
        (not_le_of_gt test)
    · grind
  obtain ⟨lost, _, scaled⟩ := inv.fast i (by grind)
  rw [← scaled] at test
  have small : τ ^ 2 * trace (update H (X i)) < 1 := by
    have h := scale_le (a := 1) (b := τ ^ 2 * trace (update H (X i))) pos
    grind
  have positive : 0 < dot (mv (remove X i) b) (mv (remove X i) b) := by
    obtain ⟨nn, z⟩ := squares (mv (remove X i) b)
    have nonzero := fun h => lost.full ⟨b, nz, z h⟩
    grind
  have := OrderedRing.mul_le_mul_of_nonneg_left (lost.trace_bound b) sq
  have := OrderedRing.mul_pos (show 0 < 1 - τ ^ 2 * trace (update H (X i)) by grind) positive
  grind

theorem planner_clear {W : Mat p p R} (inv : Inverse X (matmul W (tr W))) (i : Fin n)
    {s t ε : R} (full : LargestSingular X s) (lost : LargestSingular (remove X i) t)
    (eps : 0 ≤ ε)
    (test : let U := matmul X W
            let z := mv W (U i)
            let o := total (fun j => if j = i then 0 else dot (U i) (U j) ^ 2)
            (100 * cutoff n p s ε) ^ 2 *
              (frobeniusSq W * o + dot (U i) (U i) * dot z z) < o)
    (b : Vec p R) (nz : b ≠ (fun _ => 0)) :
    cutoff (n - 1) p t ε ^ 2 * dot b b < dot (mv (remove X i) b) (mv (remove X i) b) := by
  obtain ⟨coef, proj, _, tr⟩ := factor_terms X W i
  have off := inv.off_diagonal i
  rw [← inv.others_eq] at off
  simp only [proj] at off
  have clear := inv.clear i (100 * cutoff n p s ε) (by
    rw [tr, form, proj, coef, ← off]
    exact test) b nz
  have h := cutoff_le full lost eps
  have nn : 0 ≤ cutoff (n - 1) p t ε := OrderedRing.mul_nonneg
    (OrderedRing.mul_nonneg lost.nonneg OrderedRing.natCast_nonneg) eps
  have le : cutoff (n - 1) p t ε ≤ 100 * cutoff n p s ε := by grind
  refine lt_of_le_of_lt (OrderedRing.mul_le_mul_of_nonneg_right ?_ (squares b).1) clear
  rw [Semiring.pow_two, Semiring.pow_two]
  exact le_trans (OrderedRing.mul_le_mul_of_nonneg_right le nn)
    (OrderedRing.mul_le_mul_of_nonneg_left le (le_trans nn le))

theorem Inverse.saturated {A : Mat p p R} (inv : Inverse A H) (i : Fin p) :
    Deficient (remove A i) := by
  have bound (j : Fin p) : form H (A j) ≤ 1 := by
    have nn : 0 ≤ others A H j := (squares _).1
    rw [inv.others_eq] at nn
    apply Classical.byContradiction
    intro h
    have := OrderedRing.mul_pos (show 0 < form H (A j) by grind)
      (show 0 < form H (A j) - 1 by grind)
    grind
  have cap := total_mono (x := fun j => form H (A j) + unit i j * (1 - form H (A i)))
    (y := fun _ => 1) (by
      intro j
      have := bound j
      unfold unit
      split <;> grind)
  rw [sum_add, sum_leverage inv] at cap
  change total _ + dot (unit i) (fun _ => 1 - form H (A i)) ≤ _ at cap
  rw [dot_unit] at cap
  rw [inv.loss_iff]
  have := bound i
  grind

end Support.Deletion
