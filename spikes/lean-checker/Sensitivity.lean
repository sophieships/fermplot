import Gram

open Lean.Grind Std
namespace Spike.Linear

variable {n m p c : Nat} {R : Type} [CommRing R]

private theorem total_add (x y : Vec n R) :
    total (fun i => x i + y i) = total x + total y := by
  induction n with
  | zero => simp [total, AddCommMonoid.zero_add]
  | succ n ih =>
    simp only [total]
    rw [ih (fun i => x i.succ) (fun i => y i.succ)]
    grind

private theorem total_mul (s : R) (x : Vec n R) : total (fun i => s * x i) = s * total x := by
  induction n with
  | zero => simp [total, Semiring.mul_zero]
  | succ n ih =>
    simp only [total]
    rw [ih (fun i => x i.succ)]
    grind

theorem scale_total (s : R) (x : Vec n R) : total (fun i => x i * s) = total x * s := by
  rw [CommSemiring.mul_comm, ← total_mul]
  congr 1
  funext i
  exact CommSemiring.mul_comm _ _

private theorem total_zero : total (fun _ : Fin n => (0 : R)) = 0 := by
  induction n <;> simp [total, *, AddCommMonoid.zero_add]

private theorem total_swap (a : Mat n p R) :
    total (fun i => total (a i)) = total (fun j => total fun i => a i j) := by
  induction n with
  | zero => simp [total, total_zero]
  | succ n ih =>
    simp only [total]
    rw [ih (fun i => a i.succ), total_add]

private theorem dot_add (x y z : Vec n R) :
    dot x (fun i => y i + z i) = dot x y + dot x z := by
  unfold dot
  rw [← total_add]
  congr 1
  funext i
  grind

def info (F : Mat n p R) (P : Mat c p R) (w : Vec c R) : Mat p p R :=
  fun i j => gram F i j + total fun x => w x * (P x i * P x j)

theorem info_action (F : Mat n p R) (P : Mat c p R) (w : Vec c R) (b : Vec p R) :
    mv (info F P w) b =
      fun i => mv (tr F) (mv F b) i + mv (tr P) (fun x => w x * mv P b x) i := by
  rw [← gram_action]
  funext i
  have h : total (fun j => total fun x => w x * (P x i * P x j) * b j) =
      dot (tr P i) (fun x => w x * mv P b x) := by
    rw [← total_swap fun x j => w x * (P x i * P x j) * b j]
    unfold dot
    congr 1
    funext x
    change _ = P x i * (w x * total fun j => P x j * b j)
    rw [← total_mul, ← total_mul]
    congr 1
    funext j
    grind
  change _ = dot (gram F i) b + dot (tr P i) (fun x => w x * mv P b x)
  rw [← h]
  unfold mv dot
  rw [← total_add]
  congr 1
  funext j
  rw [info, CommSemiring.mul_comm, Semiring.left_distrib, ← total_mul]
  rw [CommSemiring.mul_comm (b j)]
  congr 2
  funext x
  grind

theorem info_form (F : Mat n p R) (P : Mat c p R) (w : Vec c R) (a b : Vec p R) :
    dot a (mv (info F P w) b) =
      dot (mv F a) (mv F b) + total fun x => w x * (mv P a x * mv P b x) := by
  rw [info_action, dot_add, adjoint (tr F), adjoint (tr P)]
  congr 1
  change total (fun x => mv P a x * (w x * mv P b x)) = _
  congr 1
  funext x
  grind

theorem info_swap (F : Mat n p R) (P : Mat c p R) (w : Vec c R) (a b : Vec p R) :
    dot a (mv (info F P w) b) = dot b (mv (info F P w) a) := by
  rw [info_form, info_form, dot_comm]
  congr 2
  funext x
  grind

def pairing (Q Z : Mat m p R) : R := total fun l => dot (Q l) (Z l)
def energy (F : Mat n p R) (U : Mat m p R) : R :=
  total fun l => dot (mv F (U l)) (mv F (U l))
def gain (U : Mat m p R) (x : Vec p R) : R := total fun l => dot x (U l) * dot x (U l)

/-- The summed variance of the rows of `Q`, defined whenever `N` can estimate every row. -/
def Variance (N : Mat p p R) (Q : Mat m p R) (v : R) : Prop :=
  ∃ Z : Mat m p R, (∀ l, mv N (Z l) = Q l) ∧ pairing Q Z = v

theorem mv_scale (X : Mat n p R) (y : Vec p R) (s : R) :
    mv X (fun i => y i * s) = fun i => mv X y i * s :=
  funext fun i => dot_scale (X i) y s

theorem scale_dot (x y : Vec n R) (s : R) : dot (fun i => x i * s) y = dot x y * s := by
  rw [dot_comm, dot_scale, dot_comm]

theorem variance_unique {F : Mat n p R} {P : Mat c p R} {w : Vec c R} {Q : Mat m p R} {v v' : R}
    (h : Variance (info F P w) Q v) (h' : Variance (info F P w) Q v') : v = v' := by
  obtain ⟨Z, hz, rfl⟩ := h
  obtain ⟨Y, hy, rfl⟩ := h'
  unfold pairing
  congr 1
  funext l
  calc
    _ = dot (Z l) (mv (info F P w) (Y l)) := by rw [hy, dot_comm]
    _ = _ := by rw [info_swap, hz, dot_comm]

theorem variance_inverse {N A : Mat p p R} (inv : ∀ z, mv N (mv A z) = z) (Q : Mat m p R) :
    Variance N Q (total fun l => dot (Q l) (mv A (Q l))) :=
  ⟨fun l => mv A (Q l), fun l => inv (Q l), rfl⟩

def frob (A B : Mat p p R) : R := total fun i => dot (A i) (B i)
def mul (A B : Mat p p R) : Mat p p R := fun i j => dot (A i) (tr B j)
def outer (v : Vec p R) : Mat p p R := fun i j => v i * v j

theorem frob_gram (U : Mat m p R) (N : Mat p p R) :
    frob (gram U) N = total fun l => dot (U l) (mv N (U l)) := by
  have h (i : Fin p) : dot (gram U i) (N i) = total fun l => U l i * dot (N i) (U l) := by
    have hg : gram U i = mv (tr U) (tr U i) := funext fun j => dot_comm _ _
    rw [hg, ← adjoint]
    refine congrArg total (funext fun l => ?_)
    change _ * dot _ _ = _
    rw [dot_comm (U l)]
    rfl
  simp only [frob, h]
  exact total_swap _

theorem frob_prior (F : Mat n p R) (U : Mat m p R) : frob (gram U) (gram F) = energy F U := by
  rw [frob_gram]
  refine congrArg total (funext fun l => ?_)
  rw [gram_action, adjoint]
  rfl

theorem frob_moment (C : Mat p p R) (Q : Mat m p R) :
    frob C (gram Q) = pairing Q fun l => mv C (Q l) := by
  have h : frob C (gram Q) = frob (gram Q) C :=
    congrArg total (funext fun i => dot_comm _ _)
  rw [h, frob_gram]
  rfl

theorem pool_gain (U : Mat m p R) (x : Vec p R) : dot (mv (tr (gram U)) x) x = gain U x := by
  rw [← adjoint, gram_action, adjoint]
  refine congrArg total (funext fun l => ?_)
  change dot (U l) x * dot (U l) x = _
  rw [dot_comm (U l)]

theorem prediction_gradient (C : Mat p p R) (sym : tr C = C) (Q : Mat m p R) :
    mul (mul C (gram Q)) C = gram fun l => mv C (Q l) := by
  funext i j
  have hc : mul C (gram Q) i = mv (gram Q) (C i) := by
    funext k
    change dot _ (fun a => gram Q a k) = dot _ _
    rw [dot_comm]
    congr 1
    funext a
    exact dot_comm _ _
  have hu (a : Fin p) : tr (fun l => mv C (Q l)) a = mv Q (C a) := funext fun l => dot_comm _ _
  change dot (mul C (gram Q) i) (tr C j) = dot (tr _ i) (tr _ j)
  rw [hc, sym, hu, hu, gram_swap, gram_action, adjoint]
  rfl

theorem target_gradient (C : Mat p p R) (j : Fin p) :
    outer (tr C j) = gram fun _ : Fin 1 => mv C (unit j) := by
  funext a b
  have h (i : Fin p) : mv C (unit j) i = C i j := (dot_comm _ _).trans (dot_unit j (C i))
  simp only [gram, dot, total, tr, h, outer, AddCommMonoid.add_zero]

variable [LE R]

/-- Information from fixed rows plus fractional weights totalling at most `k` on the pool. -/
def Feasible (F : Mat n p R) (P : Mat c p R) (k : R) (N : Mat p p R) : Prop :=
  ∃ w : Vec c R, (∀ x, 0 ≤ w x) ∧ total w ≤ k ∧ N = info F P w

def held (X : Mat n p R) (free : Vec n Bool) : Mat n p R :=
  fun i => if free i then fun _ => 0 else X i

def units (free : Vec n Bool) : R := total fun i => if free i then 1 else 0

variable [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

theorem total_le (x y : Vec n R) (h : ∀ i, x i ≤ y i) : total x ≤ total y := by
  induction n with
  | zero => exact le_refl _
  | succ n ih =>
    simp only [total]
    have := ih _ _ (fun i => h i.succ)
    have := h 0
    grind

theorem total_nonneg (x : Vec n R) (h : ∀ i, 0 ≤ x i) : 0 ≤ total x := by
  have := total_le (fun _ => 0) x h
  rwa [total_zero] at this

private theorem square_nonneg (a : R) : 0 ≤ a * a := by
  rcases IsLinearOrder.le_total 0 a with h | h
  · exact OrderedRing.mul_nonneg h h
  · exact OrderedRing.mul_nonneg_of_nonpos_of_nonpos h h

theorem info_nonneg (F : Mat n p R) (P : Mat c p R) (w : Vec c R) (hw : ∀ x, 0 ≤ w x)
    (a : Vec p R) : 0 ≤ dot a (mv (info F P w) a) := by
  rw [info_form]
  have h := (squares (mv F a)).1
  have := total_nonneg (fun x => w x * (mv P a x * mv P a x))
    fun x => OrderedRing.mul_nonneg (hw x) (square_nonneg _)
  grind

theorem tangent (F : Mat n p R) (P : Mat c p R) (w : Vec c R) (hw : ∀ x, 0 ≤ w x)
    (q u z : Vec p R) (hz : mv (info F P w) z = q) (r t : R) :
    r * t * dot q u + r * t * dot q u ≤
      t * t * dot q z + r * r * dot u (mv (info F P w) u) := by
  have h := info_nonneg F P w hw (diff (fun i => z i * t) (fun i => u i * r))
  rw [dot_diff, info_swap, info_swap F P w (fun i => u i * r), dot_diff, dot_diff,
    info_swap F P w (fun i => z i * t) (fun i => u i * r), mv_scale, mv_scale, hz,
    scale_dot, scale_dot, scale_dot, dot_scale, dot_scale, dot_scale,
    dot_comm z q, dot_comm u q] at h
  grind

theorem sensitivity_le (F : Mat n p R) (P : Mat c p R) (w : Vec c R) (U : Mat m p R) (k cap : R)
    (hw : ∀ x, 0 ≤ w x) (mass : total w ≤ k) (hc : 0 ≤ cap)
    (peak : ∀ x, gain U (P x) ≤ cap) :
    (total fun l => dot (U l) (mv (info F P w) (U l))) ≤ energy F U + k * cap := by
  have eq : (total fun l => dot (U l) (mv (info F P w) (U l))) =
      energy F U + total fun x => w x * gain U (P x) := by
    simp only [info_form]
    rw [total_add]
    unfold energy
    congr 1
    rw [total_swap fun l x => w x * (mv P (U l) x * mv P (U l) x)]
    congr 1
    funext x
    exact total_mul _ _
  have h := total_le _ _ fun x => OrderedRing.mul_le_mul_of_nonneg_left (peak x) (hw x)
  have comm : (total fun x => w x * cap) = cap * total w := by
    rw [← total_mul]
    congr 1
    funext x
    exact CommSemiring.mul_comm _ _
  have := OrderedRing.mul_le_mul_of_nonneg_left mass hc
  rw [eq]
  rw [comm] at h
  grind

/-- Weighted Cauchy--Schwarz without division. The rows of `U` may be any dual vectors. For the
shipped bounds they are `t` times the proposal's inverse information applied to `Q`. -/
theorem dual_bound (F : Mat n p R) (P : Mat c p R) (Q U : Mat m p R) (k cap r t : R)
    (hc : 0 ≤ cap) (peak : ∀ x, gain U (P x) ≤ cap) (hr : 0 ≤ r)
    (ok : r * (energy F U + k * cap) ≤ t * pairing Q U)
    {N : Mat p p R} (hN : Feasible F P k N) {v : R} (hv : Variance N Q v) :
    r * (t * pairing Q U) ≤ t * (t * v) := by
  obtain ⟨w, hw, mass, rfl⟩ := hN
  obtain ⟨Z, hz, rfl⟩ := hv
  have h := total_le _ _ fun l => tangent F P w hw (Q l) (U l) (Z l) (hz l) r t
  rw [total_add, total_add, total_mul, total_mul, total_mul] at h
  have hT := OrderedRing.mul_le_mul_of_nonneg_left
    (sensitivity_le F P w U k cap hw mass hc peak) (OrderedRing.mul_nonneg hr hr)
  have hs := OrderedRing.mul_le_mul_of_nonneg_left ok hr
  unfold pairing at *
  grind

/-- The proposal competes in its own class when the pool contains each of its free rows. -/
theorem proposal_feasible (X : Mat n p R) (free : Vec n Bool) (P : Mat c p R)
    (cover : ∀ i, free i = true → ∃ x, ∀ j, X i j = P x j) :
    Feasible (held X free) P (units free) (gram X) := by
  let choice (i : Fin n) (x : Fin c) : R :=
    if h : free i = true then unit (cover i h).choose x else 0
  have pick (f : Vec c R) (i : Fin n) : (total fun x => choice i x * f x) =
      if h : free i = true then f (cover i h).choose else 0 := by
    by_cases h : free i = true
    · simp only [choice, h, dite_true]
      exact dot_unit _ f
    · simp [choice, h, Semiring.zero_mul, total_zero]
  have mass (f : Vec c R) : (total fun x => (total fun i => choice i x) * f x) =
      total fun i => if h : free i = true then f (cover i h).choose else 0 := by
    simp only [← scale_total]
    rw [total_swap fun x i => choice i x * f x]
    exact congrArg total (funext (pick f))
  refine ⟨fun x => total fun i => choice i x, fun x => total_nonneg _ fun i => ?_, ?_, ?_⟩
  · simp only [choice, unit]
    split
    · split
      · exact le_of_lt OrderedRing.zero_lt_one
      · exact le_refl _
    · exact le_refl _
  · have h := mass fun _ => 1
    simp only [Semiring.mul_one] at h
    rw [h]
    refine le_of_eq (congrArg total (funext fun i => ?_))
    by_cases hi : free i = true <;> simp [hi]
  · funext a b
    rw [info, mass]
    unfold gram dot
    rw [← total_add]
    refine congrArg total (funext fun i => ?_)
    by_cases h : free i = true
    · have hx := (cover i h).choose_spec
      simp only [tr, held, h, ite_true, dite_true, ← hx]
      grind
    · simp [tr, held, h, AddCommMonoid.add_zero]

end Spike.Linear
