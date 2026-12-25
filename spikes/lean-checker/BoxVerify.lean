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

private def readAxis : Read Axis := do
  match ← word with
  | "A" => return .a
  | "B" => return .b
  | "C" => return .c
  | _ => failure

private def readSquares : Read (List SquareTerm) := do
  let n ← StateT.lift (← word).toNat?
  guard (n ≤ (← get).length)
  (List.range n).mapM fun _ => do
    match ← word with
    | "free" => return .free (← rat) (← vec 10 rat)
    | "axis" => return .axis (← readAxis) (← rat) (← vec 4 rat)
    | _ => failure

private def readPlan : Nat → Read Plan
  | 0 => failure
  | n+1 => do
    match ← word with
    | "leaf" => return .leaf
    | "sos" => return .sos (← readSquares) (← readSquares) (← readSquares)
    | "split" => return .split (← readAxis) (← rat) (← readPlan n) (← readPlan n)
    | _ => failure

def readModel : Read Model := do return ⟨← readInverse 10, ← vec 10 rat, ← rat, ← rat⟩

def boxProof : Read BoxProof := do
  let m ← readModel
  match ← word with
  | "cover" => return ⟨m, .cover (← readPlan (← get).length)⟩
  | "point" => return ⟨m, .point (← point)⟩
  | "straddle" => return ⟨m, .straddle (← point) (← readPlan (← get).length)⟩
  | _ => failure

def submitted (read : Read α) (raw cert : String) : Option (BoxRequest × α) := do
  let a := tokens raw
  let b := tokens cert
  guard (b.take a.length = a)
  return (← parse boxRequest a, ← parse read (b.drop a.length))

theorem submitted_echo {read : Read α} {raw cert : String} {r : BoxRequest} {c : α}
    (h : submitted read raw cert = some (r, c)) :
    ∃ tail, tokens cert = tokens raw ++ tail ∧ parse boxRequest (tokens raw) = some r ∧
      parse read tail = some c := by
  simp [submitted, Option.bind_eq_some_iff, guard] at h
  have echo := List.take_append_drop (tokens raw).length (tokens cert)
  rw [h.1] at echo
  exact ⟨_, echo.symm, h.2⟩

def verifyBox (raw cert : String) : Answer :=
  match submitted boxProof raw cert with
  | some (r, c) => boxCheck r.study c.model c.exhibit
  | none => .reject

variable {R : Type} [CommRing R] [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

theorem verifyBox_sound (e : Embedding R) (raw cert : String) (ok : verifyBox raw cert ≠ .reject) :
    ∃ r c tail, tokens cert = tokens raw ++ tail ∧ parse boxRequest (tokens raw) = some r ∧
      parse boxProof tail = some c ∧ BoxResult e r.study c.model c.exhibit (verifyBox raw cert) := by
  simp only [verifyBox] at ok ⊢
  split at ok
  · rename_i r c h
    obtain ⟨tail, echo, hr, hc⟩ := submitted_echo h
    exact ⟨r, c, tail, echo, hr, hc, by simpa only [h] using box_sound e _ _ _ ok⟩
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
