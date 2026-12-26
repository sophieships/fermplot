import Std

open Lean.Grind Std
attribute [local instance] Ring.intCast
namespace Support

abbrev Vec (n : Nat) (R : Type) := Fin n → R
abbrev Mat (n p : Nat) (R : Type) := Fin n → Vec p R
variable {n p : Nat} {R : Type}

def tr (X : Mat n p R) : Mat p n R := fun j i => X i j

variable [CommRing R]

def total : {k : Nat} → Vec k R → R
  | 0, _ => 0
  | _+1, f => f 0 + total (fun i => f i.succ)

def dot (x y : Vec n R) := total fun i => x i * y i

def mv (X : Mat n p R) (b : Vec p R) : Vec n R := fun i => dot (X i) b

def gram (X : Mat n p R) : Mat p p R := fun i j => dot (tr X i) (tr X j)

def unit (i : Fin n) : Vec n R := fun j => if i = j then 1 else 0

private theorem sum_zero : total (fun _ : Fin n => (0 : R)) = 0 := by
  induction n <;> simp [total, *, AddCommMonoid.zero_add]

theorem sum_add (x y : Vec n R) :
    total (fun i => x i + y i) = total x + total y := by
  induction n with
  | zero => simp [total, AddCommMonoid.zero_add]
  | succ n ih =>
    simp only [total]
    rw [ih (fun i => x i.succ) (fun i => y i.succ)]
    grind

theorem sum_swap (a : Mat n p R) :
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

theorem dot_scale (x y : Vec n R) (s : R) :
    dot x (fun i => y i * s) = dot x y * s := by
  unfold dot
  rw [CommSemiring.mul_comm _ s, ← sum_mul]
  congr 1
  funext i
  grind

theorem dot_scale_left (x y : Vec n R) (s : R) :
    dot (fun i => x i * s) y = dot x y * s := by
  rw [dot_comm, dot_scale, dot_comm]

theorem dot_add (x y z : Vec n R) :
    dot (fun i => x i + y i) z = dot x z + dot y z := by
  simp only [dot, Semiring.right_distrib, sum_add]

theorem total_scale (x : Vec n R) (s : R) : total (fun i => x i * s) = total x * s := by
  simpa only [dot, Semiring.one_mul] using dot_scale (fun _ => 1) x s

def form (W : Mat p p R) (x : Vec p R) := dot x (mv W x)

theorem cast_dot (x y : Vec n Int) :
    ((dot x y : Int) : R) = dot (fun i => (x i : R)) (fun i => (y i : R)) := by
  induction n with
  | zero => exact Ring.intCast_zero
  | succ n ih =>
    have h := ih (fun i => x i.succ) (fun i => y i.succ)
    simp only [dot, total, Ring.intCast_add, Ring.intCast_mul] at *
    rw [h]

def diff (x y : Vec n R) : Vec n R := fun i => x i - y i

theorem gram_action (X : Mat n p R) (b : Vec p R) :
    mv (gram X) b = mv (tr X) (mv X b) := by
  funext i
  change dot (gram X i) b = dot (tr X i) (mv X b)
  rw [adjoint X (tr X i) b]
  congr 1
  funext j
  exact dot_comm _ _

theorem dot_diff (x y z : Vec n R) : dot (diff x y) z = dot x z - dot y z := by
  induction n with
  | zero => simp [dot, total]; grind
  | succ n ih =>
    have ht := ih (fun i => x i.succ) (fun i => y i.succ) (fun i => z i.succ)
    simp only [dot, total, diff] at *
    grind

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

def frobeniusSq (E : Mat n p R) := total fun i => dot (E i) (E i)

variable [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

theorem cast_le (a b : Int) : (a : R) ≤ (b : R) ↔ a ≤ b := by
  refine ⟨OrderedRing.le_of_intCast_le_intCast a b, fun h => ?_⟩
  have := OrderedRing.nonneg_intCast_of_nonneg (R := R) (a := b - a) (by omega)
  rw [Ring.intCast_sub] at this
  grind

theorem scale_le {a b s : R} (pos : 0 < s) : a * s ≤ b * s ↔ a ≤ b := by
  refine ⟨fun h => ?_, fun h => OrderedRing.mul_le_mul_of_nonneg_right h (le_of_lt pos)⟩
  rcases lt_trichotomy a b with lt | eq | gt
  · exact le_of_lt lt
  · exact le_of_eq eq
  · have := OrderedRing.mul_pos (show 0 < a - b by grind) pos
    grind

theorem total_mono {x y : Vec n R} (h : ∀ i, x i ≤ y i) : total x ≤ total y := by
  induction n with
  | zero => exact le_refl _
  | succ n ih =>
    have := h 0
    have := ih fun i => h i.succ
    simp only [total]
    grind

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
    have := (scale_le (a := 0) (b := dot x x * dot y y - dot x y * dot x y) pos).mp (by grind)
    grind
  · rw [zx zero.symm, dot_zero, dot_zero]
    grind
  · grind

end Support
