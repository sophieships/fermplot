import Closure
import DeletionReplay
import JointReplay

def main (args : List String) : IO Unit := do
  let check ← match args with
    | ["closure"] => pure Support.Closure.accept
    | ["joint"] => pure Support.Joint.accept
    | ["deletion"] => pure Support.Deletion.accept
    | _ => throw (IO.userError "expected closure, joint or deletion")
  let input ← IO.getStdin
  repeat
    let line ← input.getLine
    if line.isEmpty then break
    IO.println (if check line.trimAscii.toString then "accept" else "reject")
