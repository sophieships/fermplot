import Checker

namespace Spike

def number (s : String) : Option Rat := do
  match s.splitOn "/" with
  | [n] => return Rat.ofInt (← n.toInt?)
  | [n, d] =>
    let den ← d.toNat?
    if h : den ≠ 0 then return Rat.normalize (← n.toInt?) den h
    else none
  | _ => none

def tokens (s : String) : List String :=
  (s.splitToList Char.isWhitespace).filter (· != "")

def readTree : Nat → List String → Option (Tree × List String)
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

def runCli (checkFiles : String → String → Verdict) (args : List String) : IO UInt32 := do
  let [raw, submitted] := args | throw (IO.userError "expected problem and certificate files")
  match checkFiles (← IO.FS.readFile raw) (← IO.FS.readFile submitted) with
  | .accept => IO.println "accept"; return 0
  | .reject => IO.println "reject"; return 1
  | .unresolved => IO.println "unresolved"; return 2

end Spike
