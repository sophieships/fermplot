import Fit

open Std Lean.Grind
namespace Spike.Linear

variable {n : Nat} {R : Type} [CommRing R]

def features (x : Point R) : Vec 10 R :=
  (#v[1, x.a, x.b, x.c, x.a*x.b, x.a*x.c, x.b*x.c, x.a*x.a, x.b*x.b, x.c*x.c]).get

def design (rows : Vec n (Point Rat)) : Mat n 10 Rat := fun i => features (rows i)

def polynomial (b : Vec 10 Rat) : Poly :=
  ⟨b 0, b 1, b 2, b 3, b 4, b 5, b 6, b 7, b 8, b 9⟩

structure Study (n : Nat) where
  revision : String
  units : Point String
  response : String
  box : Box
  limit : Option Threshold
  points : Vec n (Point Rat)
  y : Vec n Rat

structure Peak where
  claim : Claim 10
  point : Point Rat
  tree : Tree

def Study.problem (s : Study n) (c : Claim 10) : Problem :=
  ⟨s.revision, s.units, s.response, polynomial c.b, s.box, none⟩

def peak (s : Study n) (k : Peak) : Verdict :=
  let p := s.problem k.claim
  if check p ⟨p, k.point, k.claim.value, k.tree⟩ = .accept then
    fit (design s.points) s.y .prediction (features k.point) s.limit k.claim
  else .reject

variable [LE R] [LT R] (e : Embedding R)

theorem cast_features (x : Point Rat) :
    liftV e.cast (features x) = features (x.map e.cast) := by
  funext i
  match i with
  | ⟨0,_⟩ => exact e.one
  | ⟨1,_⟩ | ⟨2,_⟩ | ⟨3,_⟩ => rfl
  | ⟨4,_⟩ | ⟨5,_⟩ | ⟨6,_⟩ | ⟨7,_⟩ | ⟨8,_⟩ | ⟨9,_⟩ => exact e.mul _ _
  | ⟨_+10,h⟩ => contradiction

theorem surface_score (b : Vec 10 Rat) (x : Point R) :
    score (polynomial b) e.cast x = dot (features x) (liftV e.cast b) := by
  change _ = 1 * e.cast (b 0) + (x.a * e.cast (b 1) + (x.b * e.cast (b 2) +
    (x.c * e.cast (b 3) + (x.a*x.b * e.cast (b 4) + (x.a*x.c * e.cast (b 5) +
    (x.b*x.c * e.cast (b 6) + (x.a*x.a * e.cast (b 7) + (x.b*x.b * e.cast (b 8) +
    (x.c*x.c * e.cast (b 9) + 0)))))))))
  simp only [score, mixed, polynomial]
  grind

variable [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

def PeakResult (s : Study n) (k : Peak) (out : Verdict) : Prop :=
  let predict := fun x => dot (features x) (liftV e.cast k.claim.b)
  FitResult e (design s.points) s.y .prediction (features k.point) s.limit k.claim out ∧
    Inside e.cast s.box (k.point.map e.cast) ∧
    predict (k.point.map e.cast) = e.cast k.claim.value ∧
    ∀ x, Inside e.cast s.box x → predict x ≤ e.cast k.claim.value

theorem peak_sound (s : Study n) (k : Peak) (ok : peak s k ≠ .reject) :
    PeakResult e s k (peak s k) := by
  simp only [peak] at ok ⊢
  split at ok
  · rename_i accepted
    rw [ite_eq_left accepted]
    have result := sound e (s.problem k.claim)
      ⟨s.problem k.claim, k.point, k.claim.value, k.tree⟩ (by rw [accepted]; decide)
    simp only [Study.problem, surface_score] at result
    exact ⟨fit_sound e _ _ _ _ _ _ ok, result.2.1, result.2.2.1, result.2.2.2.1⟩
  · contradiction

end Spike.Linear
