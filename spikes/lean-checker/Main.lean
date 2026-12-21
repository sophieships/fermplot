import Input

namespace Spike

private def readLimit : List String → Option (Option Limit × List String)
  | "none" :: rest => some (none, rest)
  | side :: value :: t :: s :: lo :: hi :: rest => do
    let dir ← match side with
      | "lower" => some Side.lower
      | "upper" => some Side.upper
      | _ => none
    return (some ⟨dir, ← number value, ← number t, ← number s, ⟨← number lo, ← number hi⟩⟩, rest)
  | _ => none

private def readProblem : List String → Option (Problem × List String)
  | "max-v1" :: rev :: "A" :: ua :: "B" :: ub :: "C" :: uc :: unit ::
    k :: a :: b :: c :: ab :: ac :: bc :: aa :: bb :: cc ::
    al :: ah :: bl :: bh :: cl :: ch :: tail => do
    let poly : Poly := ⟨← number k, ← number a, ← number b, ← number c, ← number ab,
      ← number ac, ← number bc, ← number aa, ← number bb, ← number cc⟩
    let box : Box := ⟨⟨← number al, ← number ah⟩, ⟨← number bl, ← number bh⟩,
      ⟨← number cl, ← number ch⟩⟩
    let (limit, rest) ← readLimit tail
    return (⟨rev, ⟨ua, ub, uc⟩, unit, poly, box, limit⟩, rest)
  | _ => none

def problem (s : String) : Option Problem := do
  let (p, []) ← readProblem (tokens s) | none
  return p

def certificate (s : String) : Option Certificate := do
  let (p, "witness" :: a :: b :: c :: value :: tail) ← readProblem (tokens s) | none
  let (tree, []) ← readTree tail.length tail | none
  return ⟨p, ⟨← number a, ← number b, ← number c⟩, ← number value, tree⟩

def verify (raw submitted : String) : Verdict :=
  match problem raw, certificate submitted with
  | some p, some c => check p c
  | _, _ => .reject

open Std Lean.Grind in
theorem verify_sound {R : Type} [CommRing R] [LE R] [LT R] [IsLinearOrder R]
    [LawfulOrderLT R] [OrderedRing R] (e : Embedding R) (raw submitted : String)
    (ok : verify raw submitted ≠ .reject) :
    ∃ p c, problem raw = some p ∧ certificate submitted = some c ∧ c.request = p ∧
      Inside e.cast p.box (c.witness.map e.cast) ∧
      score p.poly e.cast (c.witness.map e.cast) = e.cast c.value ∧
      (∀ x, Inside e.cast p.box x → score p.poly e.cast x ≤ e.cast c.value) ∧
      MarginResult e (score p.poly e.cast (c.witness.map e.cast)) (verify raw submitted) p.limit := by
  unfold verify at ok ⊢
  split at ok
  · rename_i p c hp hc
    exact ⟨p, c, hp, hc, by simpa only [hp, hc] using sound e p c ok⟩
  · contradiction

end Spike

def main := Spike.runCli Spike.verify
