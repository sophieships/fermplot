import Checker

namespace Spike

private def number (s : String) : Option Rat := do
  match s.splitOn "/" with
  | [n] => return Rat.ofInt (← n.toInt?)
  | [n, d] =>
    let den ← d.toNat?
    if h : den ≠ 0 then return Rat.normalize (← n.toInt?) den h
    else none
  | _ => none

private def tokens (s : String) : List String :=
  (s.splitToList Char.isWhitespace).filter (· != "")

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

private def readTree : Nat → List String → Option (Tree × List String)
  | _ + 1, "leaf" :: a :: b :: c :: bound :: rest => do
    return (.leaf ⟨← number a, ← number b, ← number c⟩ (← number bound), rest)
  | n + 1, "split" :: label :: cut :: tail => do
    let d ← match label with
      | "A" => some Axis.a
      | "B" => some Axis.b
      | "C" => some Axis.c
      | _ => none
    let r ← number cut
    let (leftTree, rest) ← readTree n tail
    let (rightTree, rest) ← readTree n rest
    return (.split d r leftTree rightTree, rest)
  | _, _ => none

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

def main (args : List String) : IO UInt32 := do
  let [raw, submitted] := args | throw (IO.userError "expected problem and certificate files")
  match Spike.verify (← IO.FS.readFile raw) (← IO.FS.readFile submitted) with
  | .accept => IO.println "accept"; return 0
  | .reject => IO.println "reject"; return 1
  | .unresolved => IO.println "unresolved"; return 2
