import Bounds

open Lean.Grind Std
namespace Spike.Linear

abbrev Vec (n : Nat) (R : Type) := Fin n → R
abbrev Mat (n p : Nat) (R : Type) := Fin n → Vec p R
variable {n p : Nat} {R : Type}

def tr (X : Mat n p R) : Mat p n R := fun j i => X i j

def liftV (f : Rat → R) (x : Vec n Rat) : Vec n R := fun i => f (x i)
def liftM (f : Rat → R) (X : Mat n p Rat) : Mat n p R := fun i => liftV f (X i)

variable [CommRing R]

def total : {k : Nat} → Vec k R → R
  | 0, _ => 0
  | _+1, f => f 0 + total (fun i => f i.succ)

def dot (x y : Vec n R) := total fun i => x i * y i

def mv (X : Mat n p R) (b : Vec p R) : Vec n R := fun i => dot (X i) b

def gram (X : Mat n p R) : Mat p p R := fun i j => dot (tr X i) (tr X j)

def unit (i : Fin n) : Vec n R := fun j => if i = j then 1 else 0

def diff (x y : Vec n R) : Vec n R := fun i => x i - y i

def rss (X : Mat n p R) (y : Vec n R) (b : Vec p R) :=
  dot (diff y (mv X b)) (diff y (mv X b))

private theorem sum_zero : total (fun _ : Fin n => (0 : R)) = 0 := by
  induction n <;> simp [total, *, AddCommMonoid.zero_add]

private theorem sum_add (x y : Vec n R) :
    total (fun i => x i + y i) = total x + total y := by
  induction n with
  | zero => simp [total, AddCommMonoid.zero_add]
  | succ n ih =>
    simp only [total]
    rw [ih (fun i => x i.succ) (fun i => y i.succ)]
    grind

private theorem sum_swap (a : Mat n p R) :
    total (fun i => total (a i)) = total (fun j => total (tr a j)) := by
  induction n with
  | zero => simp [total, sum_zero]
  | succ n ih =>
    simp only [total, tr]
    rw [ih (fun i => a i.succ), sum_add]
    rfl

private theorem sum_mul (s : R) (x : Vec n R) :
    total (fun i => s * x i) = s * total x := by
  induction n with
  | zero => simp [total, Semiring.mul_zero]
  | succ n ih =>
    simp only [total]
    rw [ih (fun i => x i.succ)]
    grind

theorem dot_comm (x y : Vec n R) : dot x y = dot y x := by
  unfold dot
  congr 1
  funext i
  grind

theorem dot_zero (x : Vec n R) : dot (fun _ => 0) x = 0 := by
  simp only [dot, Semiring.zero_mul, sum_zero]

theorem dot_unit (i : Fin n) (x : Vec n R) : dot (unit i) x = x i := by
  induction n with
  | zero => exact i.elim0
  | succ n ih =>
    cases i using Fin.cases with
    | zero =>
      simp [dot, total, unit, Ne.symm (Fin.succ_ne_zero _), Semiring.one_mul,
        Semiring.zero_mul, sum_zero, AddCommMonoid.add_zero]
    | succ k =>
      simpa [dot, total, unit, Fin.succ_ne_zero, Semiring.zero_mul, AddCommMonoid.zero_add]
        using ih k (fun i => x i.succ)

theorem adjoint (X : Mat n p R) (w : Vec n R) (b : Vec p R) :
    dot w (mv X b) = dot (mv (tr X) w) b := by
  rw [dot_comm _ b]
  simp only [mv, dot, ← sum_mul, tr]
  rw [sum_swap (fun i j => w i * (X i j * b j))]
  unfold tr
  congr 1
  funext i
  congr 1
  funext j
  grind

theorem gram_action (X : Mat n p R) (b : Vec p R) :
    mv (gram X) b = mv (tr X) (mv X b) := by
  funext i
  change dot (gram X i) b = dot (tr X i) (mv X b)
  rw [adjoint X (tr X i) b]
  congr 1
  funext j
  exact dot_comm _ _

theorem gram_swap (X : Mat n p R) (b c : Vec p R) :
    dot (mv (gram X) b) c = dot b (mv (gram X) c) := by
  rw [gram_action, gram_action, ← adjoint, dot_comm b, ← adjoint, dot_comm]

theorem dot_diff (x y z : Vec n R) : dot (diff x y) z = dot x z - dot y z := by
  induction n with
  | zero => simp [dot, total]; grind
  | succ n ih =>
    have ht := ih (fun i => x i.succ) (fun i => y i.succ) (fun i => z i.succ)
    simp only [dot, total, diff] at *
    grind

theorem mv_diff (X : Mat n p R) (a b : Vec p R) :
    mv X (diff a b) = diff (mv X a) (mv X b) := by
  funext i
  simp only [mv, diff]
  exact (dot_comm _ _).trans ((dot_diff a b (X i)).trans
    (by rw [dot_comm a, dot_comm b]))

theorem dot_scale (x y : Vec n R) (s : R) :
    dot x (fun i => y i * s) = dot x y * s := by
  unfold dot
  rw [CommSemiring.mul_comm _ s, ← sum_mul]
  congr 1
  funext i
  grind

variable [LE R] [LT R] (e : Embedding R)

theorem cast_dot (x y : Vec n Rat) :
    e.cast (dot x y) = dot (liftV e.cast x) (liftV e.cast y) := by
  induction n with
  | zero => exact e.zero
  | succ n ih =>
    have ht := ih (fun i => x i.succ) (fun i => y i.succ)
    simp only [dot, total, liftV, e.add, e.mul] at *
    rw [ht]

theorem cast_mv (X : Mat n p Rat) (b : Vec p Rat) :
    liftV e.cast (mv X b) = mv (liftM e.cast X) (liftV e.cast b) := by
  funext i
  exact cast_dot e (X i) b

theorem cast_gram (X : Mat n p Rat) :
    liftM e.cast (gram X) = gram (liftM e.cast X) := by
  funext i j
  exact cast_dot e _ _

theorem cast_diff (x y : Vec n Rat) :
    liftV e.cast (diff x y) = diff (liftV e.cast x) (liftV e.cast y) := by
  funext i
  exact e.sub _ _

variable [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

theorem squares (x : Vec n R) :
    0 ≤ dot x x ∧ (dot x x = 0 → x = fun _ => 0) := by
  induction n with
  | zero =>
    refine ⟨le_refl _, fun _ => ?_⟩
    funext i
    exact i.elim0
  | succ n ih =>
    obtain ⟨h, hz⟩ := ih fun i => x i.succ
    have hsq : 0 ≤ x 0 * x 0 := by
      rcases IsLinearOrder.le_total 0 (x 0) with ht | ht
      · exact OrderedRing.mul_nonneg ht ht
      · exact OrderedRing.mul_nonneg_of_nonpos_of_nonpos ht ht
    simp only [dot, total] at *
    refine ⟨by grind, fun ht => ?_⟩
    have he := hz (by grind)
    funext i
    cases i using Fin.cases with
    | zero =>
      rcases lt_trichotomy 0 (x 0) with hp | hp | hp
      · have := OrderedRing.mul_pos hp hp
        grind
      · exact hp.symm
      · have := OrderedRing.mul_pos_of_neg_of_neg hp hp
        grind
    | succ j => exact congrFun he j

end Spike.Linear
