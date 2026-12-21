import BoxDecision
import StudyInput

open Std Lean.Grind
namespace Spike.Linear

structure BoxRequest where
  n : Nat
  study : Study n

structure BoxProof where
  model : Model
  exhibit : Exhibit

def boxRequest : Read BoxRequest := do
  guard ((← word) = "box-v1")
  let revision ← word
  let response ← word
  let n ← count
  guard ((← word) = "one-new")
  guard ((← word).toNat? = some (n - 10))
  return ⟨n, ← readStudy revision response n⟩

private def readPlan : Nat → Read Plan
  | 0 => failure
  | n+1 => do
    match ← word with
    | "leaf" => return .leaf
    | "split" =>
      let d ← match ← word with
        | "A" => pure Axis.a
        | "B" => pure Axis.b
        | "C" => pure Axis.c
        | _ => failure
      return .split d (← rat) (← readPlan n) (← readPlan n)
    | _ => failure

def boxProof : Read BoxProof := do
  let m : Model := ⟨← readInverse 10, ← vec 10 rat, ← rat, ← rat⟩
  match ← word with
  | "cover" => return ⟨m, .cover (← readPlan (← get).length)⟩
  | "point" => return ⟨m, .point (← point)⟩
  | "straddle" => return ⟨m, .straddle (← point) (← readPlan (← get).length)⟩
  | _ => failure

def verifyBox (raw cert : String) : Answer :=
  let a := tokens raw
  let b := tokens cert
  if b.take a.length = a then
    match parse boxRequest a, parse boxProof (b.drop a.length) with
    | some r, some c => boxCheck r.study c.model c.exhibit
    | _, _ => .reject
  else .reject

variable {R : Type} [CommRing R] [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

theorem verifyBox_sound (e : Embedding R) (raw cert : String) (ok : verifyBox raw cert ≠ .reject) :
    ∃ r c tail, tokens cert = tokens raw ++ tail ∧ parse boxRequest (tokens raw) = some r ∧
      parse boxProof tail = some c ∧ BoxResult e r.study c.model c.exhibit (verifyBox raw cert) := by
  simp only [verifyBox] at ok ⊢
  split at ok
  · rename_i same
    rw [ite_eq_left same]
    split at ok
    · rename_i r c hr hc
      have h := List.take_append_drop (tokens raw).length (tokens cert)
      rw [same] at h
      refine ⟨r, c, _, h.symm, hr, hc, ?_⟩
      simpa only [hr, hc] using box_sound e _ _ _ ok
    · contradiction
  · contradiction

def Answer.output : Answer → String × UInt32
  | .accept => ("accept", 0)
  | .reject => ("reject", 1)
  | .unresolved _ => ("unresolved", 2)
  | .incomplete => ("incomplete", 3)
  | .unsupported _ => ("unsupported", 4)
  | .uncleared _ => ("uncleared", 5)
  | .outside => ("outside", 6)

end Spike.Linear

def main (args : List String) : IO UInt32 := do
  let [raw, cert] := args | throw (IO.userError "expected problem and certificate files")
  let result := Spike.Linear.verifyBox (← IO.FS.readFile raw) (← IO.FS.readFile cert)
  IO.println result.output.1
  return result.output.2
