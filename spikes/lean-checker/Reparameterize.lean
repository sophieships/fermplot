import Fit

open Lean.Grind Std
namespace Spike.Linear

variable {m n p : Nat} {R : Type} [CommRing R]

/-- The product `X T`. Its row `i` is `Tᵀ` applied to row `i` of `X`, so it is the
design `X` with its features rewritten through `T`, and a query `q` becomes `mv (tr T) q`. -/
def recode (X : Mat n p R) (T : Mat p m R) : Mat n m R := fun i => mv (tr T) (X i)

theorem dot_ext {x y : Vec n R} (h : ∀ c, dot x c = dot y c) : x = y := by
  funext i
  have := h (unit i)
  rwa [dot_comm, dot_unit, dot_comm, dot_unit] at this

theorem mat_ext {X Y : Mat n p R} (h : ∀ c, mv X c = mv Y c) : X = Y :=
  funext fun i => dot_ext fun c => congrFun (h c) i

theorem mv_recode (X : Mat n p R) (T : Mat p m R) (c : Vec m R) :
    mv (recode X T) c = mv X (mv T c) :=
  funext fun i => (adjoint T (X i) c).symm

theorem mv_tr_recode (X : Mat n p R) (T : Mat p m R) (w : Vec n R) :
    mv (tr (recode X T)) w = mv (tr T) (mv (tr X) w) :=
  dot_ext fun c => by rw [← adjoint, mv_recode, adjoint, adjoint]

theorem mv_unit (c : Vec p R) : mv unit c = c := funext fun i => dot_unit i c

theorem gram_recode (X : Mat n p R) (T : Mat p m R) :
    gram (recode X T) = recode (tr T) (recode (gram X) T) :=
  mat_ext fun c => by rw [gram_action, mv_recode, mv_tr_recode, mv_recode, mv_recode, gram_action]

theorem rss_recode (X : Mat n p R) (T : Mat p m R) (y : Vec n R) (c : Vec m R) :
    rss (recode X T) y c = rss X y (mv T c) := by rw [rss, mv_recode, rss]

/-- `S` is the two-sided inverse of the feature transform `T`. -/
structure Basis (T S : Mat p p R) : Prop where
  right : ∀ c, mv T (mv S c) = c
  left : ∀ c, mv S (mv T c) = c

theorem Basis.symm {T S : Mat p p R} (h : Basis T S) : Basis S T := ⟨h.left, h.right⟩

theorem basis_iff {T S : Mat p p R} : Basis T S ↔ recode T S = unit ∧ recode S T = unit := by
  constructor
  · exact fun h => ⟨mat_ext fun c => by rw [mv_recode, mv_unit, h.right],
      mat_ext fun c => by rw [mv_recode, mv_unit, h.left]⟩
  · exact fun h => ⟨fun c => by rw [← mv_recode, h.1, mv_unit],
      fun c => by rw [← mv_recode, h.2, mv_unit]⟩

def basisCheck (T S : Mat p p Rat) : Bool :=
  decide (∀ i j, recode T S i j = unit i j ∧ recode S T i j = unit i j)

theorem basisCheck_iff (T S : Mat p p Rat) : basisCheck T S ↔ Basis T S := by
  rw [basis_iff, basisCheck, decide_eq_true_eq]
  exact ⟨fun h => ⟨funext fun i => funext fun j => (h i j).1,
    funext fun i => funext fun j => (h i j).2⟩,
    fun h i j => ⟨congrFun (congrFun h.1 i) j, congrFun (congrFun h.2 i) j⟩⟩

section Cast
variable [LE R] [LT R] (e : Embedding R)

theorem cast_recode (X : Mat n p Rat) (T : Mat p m Rat) :
    liftM e.cast (recode X T) = recode (liftM e.cast X) (liftM e.cast T) :=
  funext fun i => cast_mv e (tr T) (X i)

theorem cast_unit : liftM e.cast (unit : Mat p p Rat) = unit := by
  funext i j
  simp only [liftM, liftV, unit]
  split
  · exact e.one
  · exact e.zero

theorem basis_sound (T S : Mat p p Rat) (ok : basisCheck T S) :
    Basis (liftM e.cast T) (liftM e.cast S) := by
  have h := basis_iff.mp ((basisCheck_iff T S).mp ok)
  rw [basis_iff, ← cast_recode, ← cast_recode, h.1, h.2, cast_unit]
  exact ⟨rfl, rfl⟩

end Cast

/-- `S B Sᵀ`, the inverse Gram matrix in the new features. -/
def movedInverse (S B : Mat p p R) : Mat p p R := recode (recode S B) (tr S)

theorem mv_moved (S B : Mat p p R) (z : Vec p R) :
    mv (movedInverse S B) z = mv S (mv B (mv (tr S) z)) := by
  rw [movedInverse, mv_recode, mv_recode]

theorem Basis.transpose {T S : Mat p p R} (h : Basis T S) : Basis (tr S) (tr T) :=
  ⟨fun q => dot_ext fun c => by rw [← adjoint, ← adjoint, h.right],
    fun q => dot_ext fun c => by rw [← adjoint, ← adjoint, h.left]⟩

section Invariance
variable {T S : Mat p p R} (h : Basis T S)
include h

theorem recode_cancel (X : Mat n p R) : recode (recode X T) S = X :=
  mat_ext fun c => by rw [mv_recode, mv_recode, h.right]

theorem moved_inverse {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) :
    RightInverse (recode X T) (movedInverse S B) := fun z => by
  rw [gram_action, mv_moved, mv_recode, h.right, mv_tr_recode, ← gram_action, inv,
    h.transpose.left]

theorem inverse_exists_iff (X : Mat n p R) :
    (∃ D, RightInverse (recode X T) D) ↔ ∃ B, RightInverse X B := by
  constructor
  · rintro ⟨D, inv⟩
    have := moved_inverse h.symm inv
    rw [recode_cancel h] at this
    exact ⟨_, this⟩
  · exact fun ⟨_, inv⟩ => ⟨_, moved_inverse h inv⟩

theorem effect_invariant (q b : Vec p R) : dot (mv (tr T) q) (mv S b) = dot q b := by
  rw [← adjoint, h.right]

theorem predictions_invariant (X : Mat n p R) (b : Vec p R) :
    mv (recode X T) (mv S b) = mv X b := by rw [mv_recode, h.right]

theorem rss_invariant (X : Mat n p R) (y : Vec n R) (b : Vec p R) :
    rss (recode X T) y (mv S b) = rss X y b := by rw [rss_recode, h.right]

variable {X : Mat n p R} {B D : Mat p p R} (inv : RightInverse X B)
  (new : RightInverse (recode X T) D)
include inv new

/-- However the inverse in the new features was computed, it is `S B Sᵀ`. -/
theorem inverse_moved : D = movedInverse S B :=
  mat_ext fun z => unique_solution new (by rw [new, moved_inverse h inv])

theorem beta_moved (y : Vec n R) : beta (recode X T) D y = mv S (beta X B y) := by
  rw [inverse_moved h inv new, beta, mv_moved, mv_tr_recode, h.transpose.right]
  rfl

theorem fitted_invariant (y : Vec n R) :
    mv (recode X T) (beta (recode X T) D y) = mv X (beta X B y) := by
  rw [beta_moved h inv new, predictions_invariant h]

theorem prediction_invariant (y : Vec n R) (q : Vec p R) :
    dot (mv (tr T) q) (beta (recode X T) D y) = dot q (beta X B y) := by
  rw [beta_moved h inv new, effect_invariant h]

theorem leverage_invariant (q : Vec p R) : leverage D (mv (tr T) q) = leverage B q := by
  rw [inverse_moved h inv new, leverage, mv_moved, h.transpose.right, effect_invariant h]
  rfl

theorem residual_invariant (y : Vec n R) :
    rss (recode X T) y (beta (recode X T) D y) = rss X y (beta X B y) := by
  rw [beta_moved h inv new, rss_invariant h]

end Invariance

/-- Three passing rational checks give every invariance over any ring the rationals embed in, for
measurements and queries that need not be rational. -/
theorem certified_invariant [LE R] [LT R] (e : Embedding R) (X : Mat n p Rat) {T S : Mat p p Rat}
    {C D : Inverse p} (ok : basisCheck T S) (old : gramCheck X C) (new : gramCheck (recode X T) D)
    (y : Vec n R) (q : Vec p R) :
    let A := liftM e.cast X
    let M := liftM e.cast T
    let b := beta A (liftM e.cast C.matrix) y
    let b' := beta (recode A M) (liftM e.cast D.matrix) y
    b' = mv (liftM e.cast S) b ∧ mv (recode A M) b' = mv A b ∧
      dot (mv (tr M) q) b' = dot q b ∧
      leverage (liftM e.cast D.matrix) (mv (tr M) q) = leverage (liftM e.cast C.matrix) q ∧
      rss (recode A M) y b' = rss A y b := by
  have h := basis_sound e T S ok
  have inv := gram_sound e X C old
  have inv' := gram_sound e _ D new
  rw [cast_recode] at inv'
  exact ⟨beta_moved h inv inv' y, fitted_invariant h inv inv' y,
    prediction_invariant h inv inv' y q, leverage_invariant h inv inv' q,
    residual_invariant h inv inv' y⟩

/-- The checker returns the same verdict in either set of features, for any two inverse
certificates that pass their own Gram check. -/
theorem fit_reparameterized (X : Mat n p Rat) (y : Vec n Rat) (kind : Target) (q : Vec p Rat)
    (l : Option Threshold) (c : Claim p) {T S : Mat p p Rat} (ok : basisCheck T S)
    (D : Inverse p) (old : gramCheck X c.inv) (new : gramCheck (recode X T) D) :
    fit (recode X T) y kind (mv (tr T) q) l {c with inv := D, b := mv S c.b} =
      fit X y kind q l c := by
  have h := (basisCheck_iff T S).mp ok
  have inv : RightInverse X c.inv.matrix := gram_sound rationals X c.inv old
  have inv' : RightInverse (recode X T) D.matrix := gram_sound rationals _ D new
  have lev := leverage_invariant h inv inv'
  have coefficients : (∀ i, mv S c.b i = beta (recode X T) D.matrix y i) ↔
      ∀ i, c.b i = beta X c.inv.matrix y i := by
    rw [beta_moved h inv inv']
    refine ⟨fun g => ?_, fun g i => by rw [funext g]⟩
    have := congrArg (mv T) (funext g)
    rw [h.right, h.right] at this
    exact congrFun this
  have support : supported (recode X T) {c with inv := D, b := mv S c.b} kind =
      supported X c kind := by
    cases kind
    · simp only [supported]
      congr 1
      exact propext (exists_congr fun i => by rw [← lev (X i)]; rfl)
    · rfl
  simp only [fit, old, new, coefficients, rss_invariant h, lev, effect_invariant h, support]

variable [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

/-- Coefficients fitted in the new features and mapped back by `T` are the unique least-squares
coefficients of the original design. -/
theorem least_squares_back {T S : Mat p p R} (h : Basis T S) {X : Mat n p R} {D : Mat p p R}
    (new : RightInverse (recode X T) D) (y : Vec n R) (c : Vec p R) :
    rss X y (mv T (beta (recode X T) D y)) ≤ rss X y c ∧
    (rss X y c = rss X y (mv T (beta (recode X T) D y)) → c = mv T (beta (recode X T) D y)) := by
  have best := least_squares new y (mv S c)
  rw [rss_invariant h, rss_recode] at best
  exact ⟨best.1, fun e => by rw [← best.2 e, h.right]⟩

end Spike.Linear
