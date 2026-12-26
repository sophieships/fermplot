import JointReplay

def main (args : List String) : IO Unit := do
  let check ← match args with
    | ["joint"] => pure Support.Joint.accept
    | _ => throw (IO.userError "expected joint")
  let input ← IO.getStdin
  repeat
    let line ← input.getLine
    if line.isEmpty then break
    IO.println (if check line.trimAscii.toString then "accept" else "reject")
