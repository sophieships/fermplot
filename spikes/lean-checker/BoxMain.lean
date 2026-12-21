import BoxVerify

def main (args : List String) : IO UInt32 := do
  let [raw, cert] := args | throw (IO.userError "expected problem and certificate files")
  let result := Spike.Linear.verifyBox (← IO.FS.readFile raw) (← IO.FS.readFile cert)
  IO.println result.output.1
  return result.output.2
