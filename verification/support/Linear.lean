import Std

open Lean.Grind Std
attribute [local instance] Ring.intCast
namespace Support

abbrev Vec (n : Nat) (R : Type) := Fin n → R
variable {n : Nat} {R : Type} [CommRing R]

def total : {k : Nat} → Vec k R → R
  | 0, _ => 0
  | _+1, f => f 0 + total (fun i => f i.succ)

def dot (x y : Vec n R) := total fun i => x i * y i

theorem sum_add (x y : Vec n R) :
    total (fun i => x i + y i) = total x + total y := by
  induction n with
  | zero => simp [total, AddCommMonoid.zero_add]
  | succ n ih =>
    simp only [total]
    rw [ih (fun i => x i.succ) (fun i => y i.succ)]
    grind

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

end Support
