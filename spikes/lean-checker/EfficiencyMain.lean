import Efficiency

open Std Lean.Grind
namespace Spike.Linear

def planAnswer (raw cert : String) : String :=
  if verifyPlan raw cert = .accept then "accept" else "reject"

theorem planAnswer_iff (raw cert : String) :
    planAnswer raw cert = "accept" ↔ verifyPlan raw cert = .accept := by
  unfold planAnswer
  split <;> simp [*]

section
variable {R : Type} [CommRing R] [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]
  (e : Embedding R)

/-- **What `accept` proves.** The problem file parsed. The proposal is one of the allocations it is
compared with, its variance `v` exists, and no allocation has a variance below `bound * v`. The
certificate file appears nowhere in the conclusion. -/
theorem planAnswer_sound (raw cert : String) (ok : planAnswer raw cert = "accept") :
    ∃ a, parse readPlan (tokens raw) = some a ∧ PlanResult e a :=
  verifyPlan_sound e raw cert ((planAnswer_iff _ _).mp ok)
end

def filePairs : List α → Option (List (α × α))
  | [] => some []
  | raw :: cert :: rest => (filePairs rest).map ((raw, cert) :: ·)
  | [_] => none

end Spike.Linear

/-- Arguments alternate problem and certificate files. Prints one line for each pair. The exit
status is 0 only when every pair is accepted, otherwise 2. Lean uses 1 when the program fails. -/
def main (args : List String) : IO UInt32 := do
  let some (pair :: rest) := Spike.Linear.filePairs args
    | throw (IO.userError "expected pairs of problem and certificate files")
  let mut code := 0
  for (raw, cert) in pair :: rest do
    let answer := Spike.Linear.planAnswer (← IO.FS.readFile raw) (← IO.FS.readFile cert)
    IO.println answer
    unless answer = "accept" do code := 2
  return code
