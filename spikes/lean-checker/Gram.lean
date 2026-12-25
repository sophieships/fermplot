import Linear

open Lean.Grind Std
namespace Spike.Linear

variable {n p : Nat} {R : Type} [CommRing R]

structure Inverse (p : Nat) where
  d : Int
  C : Mat p p Int

def Inverse.scaled (D : Inverse p) : Mat p p Rat := fun i j => (D.C i j : Rat)

def Inverse.matrix (D : Inverse p) : Mat p p Rat :=
  fun i j => D.scaled i j * (D.d : Rat)⁻¹

def gramCheck (X : Mat n p Rat) (D : Inverse p) : Bool :=
  let G := Vector.ofFn fun i => Vector.ofFn (gram X i)
  decide (0 < D.d ∧ ∀ i j, dot (fun k => G[i][k]) (tr D.scaled j) =
    if i = j then (D.d : Rat) else 0)

theorem gramCheck_iff (X : Mat n p Rat) (D : Inverse p) :
    gramCheck X D ↔ 0 < D.d ∧ ∀ i j, dot (gram X i) (tr D.scaled j) =
      if i = j then (D.d : Rat) else 0 := by
  simp [gramCheck]

def RightInverse (X : Mat n p R) (B : Mat p p R) : Prop :=
  ∀ z, mv (gram X) (mv B z) = z

theorem gram_sound [LE R] [LT R] (e : Embedding R) (X : Mat n p Rat) (D : Inverse p) (ok : gramCheck X D) :
    RightInverse (liftM e.cast X) (liftM e.cast D.matrix) := by
  rw [gramCheck_iff] at ok
  have hd : (D.d : Rat) ≠ 0 := Rat.ne_of_gt (Rat.intCast_pos.mpr ok.1)
  intro z
  funext i
  change dot (gram (liftM e.cast X) i) (mv (liftM e.cast D.matrix) z) = z i
  rw [adjoint, ← dot_unit i z]
  congr 1
  funext j
  rw [← cast_gram e X]
  change dot (liftV e.cast (tr D.matrix j)) (liftV e.cast (gram X i)) = _
  rw [← cast_dot, dot_comm]
  change e.cast (dot (gram X i) (fun k => tr D.scaled j k * (D.d : Rat)⁻¹)) = _
  rw [dot_scale, ok.2 i j]
  by_cases h : i = j
  · simp [unit, h, Rat.mul_inv_cancel _ hd, e.one]
  · simp [unit, h, Rat.zero_mul, e.zero]

theorem unique_solution {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B)
    {b c : Vec p R} (h : mv (gram X) b = mv (gram X) c) : b = c := by
  funext i
  have he := congrArg (dot (mv B (unit i))) h
  rwa [← gram_swap, ← gram_swap, inv, dot_unit, dot_unit] at he

theorem injective {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B)
    {b c : Vec p R} (h : mv X b = mv X c) : b = c :=
  unique_solution inv (by rw [gram_action, gram_action, h])

def beta (X : Mat n p R) (B : Mat p p R) (y : Vec n R) := mv B (mv (tr X) y)
def leverage (B : Mat p p R) (q : Vec p R) := dot q (mv B q)

theorem leverage_identity {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B)
    (q : Vec p R) :
    leverage B q = dot (mv X (mv B q)) (mv X (mv B q)) := by
  rw [adjoint, ← gram_action, inv]
  rfl

private theorem orthogonal {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B)
    (y : Vec n R) (c : Vec p R) : dot (diff y (mv X (beta X B y))) (mv X c) = 0 := by
  rw [dot_diff, adjoint, adjoint X (mv X _), ← gram_action, beta, inv]
  grind

theorem translated {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B)
    (y : Vec n R) (u : Vec p R) :
    beta X B (diff y (mv X u)) = diff (beta X B y) u ∧
    rss X (diff y (mv X u)) (beta X B (diff y (mv X u))) = rss X y (beta X B y) := by
  have h : beta X B (diff y (mv X u)) = diff (beta X B y) u := by
    apply unique_solution inv
    rw [mv_diff, beta, beta, inv, inv, mv_diff, gram_action]
  refine ⟨h, ?_⟩
  have residual : diff (diff y (mv X u)) (mv X (diff (beta X B y) u)) =
      diff y (mv X (beta X B y)) := by
    rw [mv_diff]
    funext i
    simp only [diff]
    grind
  rw [h, rss, residual]
  rfl

variable [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

theorem least_squares {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B)
    (y : Vec n R) (c : Vec p R) :
    rss X y (beta X B y) ≤ rss X y c ∧
    (rss X y c = rss X y (beta X B y) → c = beta X B y) := by
  let b := beta X B y
  let r := diff y (mv X b)
  let v := diff (mv X c) (mv X b)
  have hrv : dot r v = 0 := by
    unfold v
    rw [← mv_diff]
    exact orthogonal inv _ _
  have hr : diff y (mv X c) = diff r v := by
    funext i
    simp only [r, v, diff]
    grind
  have pyth : rss X y c = rss X y b + dot v v := by
    change dot (diff y (mv X c)) (diff y (mv X c)) = dot r r + dot v v
    rw [hr, dot_diff r v, dot_comm r (diff r v), dot_comm v (diff r v),
      dot_diff r v r, dot_diff r v v, dot_comm v r, hrv]
    grind
  have ⟨hn, hz⟩ := squares v
  change rss X y b ≤ rss X y c ∧ (rss X y c = rss X y b → c = b)
  refine ⟨by grind, fun h => injective inv ?_⟩
  have hv := hz (by grind)
  funext i
  have hi := congrFun hv i
  change mv X c i - mv X b i = 0 at hi
  grind

end Spike.Linear
