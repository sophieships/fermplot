import Linear

open Lean.Grind Std
attribute [local instance] Ring.intCast
namespace Support

structure Fit (n p : Nat) where
  rows : Mat n p Int
  scale : Int
  weights : Mat p p Int
  divisor : Int
  maximum : Int

variable {n p : Nat} (f : Fit n p)

/-- Check the normalized weights against every row, including replicates. -/
def Fit.valid : Bool := decide (
  0 < f.scale ∧ 0 < f.divisor ∧
  (∀ i j, f.weights i j = f.weights j i) ∧
  (∀ i j, dot (gram f.rows i) (tr f.weights j) = if i = j then f.divisor else 0) ∧
  (∃ i, form f.weights (f.rows i) = f.maximum) ∧
  (∀ i, form f.weights (f.rows i) ≤ f.maximum))

variable {R : Type} [Field R]

def decode (q : Vec p Int) (t : Int) : Vec p R := fun i => (q i : R) * (t : R)⁻¹

def Fit.design : Mat n p R := fun i => decode (f.rows i) f.scale

def Fit.inverse : Mat p p R :=
  fun i j => (f.weights i j : R) * ((f.scale : R) * f.scale * (f.divisor : R)⁻¹)

variable [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]
variable {f}

theorem Fit.divisor_pos (ok : f.valid) : 0 < (f.divisor : R) :=
  OrderedRing.pos_intCast_of_pos _ (_root_.of_decide_eq_true ok).2.1

theorem Fit.scale_pos (ok : f.valid) : 0 < (f.scale : R) :=
  OrderedRing.pos_intCast_of_pos _ (_root_.of_decide_eq_true ok).1

/-- The matrix used to interpret the decisions solves the normal equations. -/
theorem inverse_correct (ok : f.valid) (x : Vec p R) :
    mv (gram f.design) (mv f.inverse x) = x := by
  have hs : (f.scale : R) ≠ 0 := by have := Fit.scale_pos (R := R) ok; grind
  have hd : (f.divisor : R) ≠ 0 := by have := Fit.divisor_pos (R := R) ok; grind
  funext i
  change dot (gram f.design i) (mv f.inverse x) = x i
  rw [adjoint, ← dot_unit i x]
  congr 1
  funext j
  change dot (tr f.inverse j) (gram f.design i) = (unit i j : R)
  have g : gram f.design i = fun k => ((gram f.rows i k : Int) : R) *
      (f.scale : R)⁻¹ * (f.scale : R)⁻¹ := by
    funext k
    unfold gram tr Fit.design decode
    rw [dot_scale, dot_scale_left, cast_dot]
  rw [g, dot_scale, dot_scale]
  change dot (fun k => ((tr f.weights j k : Int) : R) * _) _ * _ * _ = _
  rw [dot_scale_left, dot_comm, ← cast_dot, (_root_.of_decide_eq_true ok).2.2.2.1 i j]
  by_cases h : i = j
  · simp only [h, unit, ite_true]
    grind
  · simp only [unit, ite_eq_right h, Ring.intCast_zero, Semiring.zero_mul]

end Support
