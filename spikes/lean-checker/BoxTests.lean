import BoxMain
import BoxTranslation
open Spike Spike.Linear

private def expect (name raw cert : String) (want : Answer) : IO Unit := do
  let got := verifyBox raw cert
  unless got = want do throw (IO.userError s!"{name}: expected {want.output.1}, got {got.output.1}")
  IO.println s!"{name}: {got.output.1}"

private def sample (raw cert : String) : IO (String × String) := do
  let data ← IO.FS.readFile raw
  let proof ← IO.FS.readFile cert
  return (data, (proof.drop data.length).toString)

private def noisy : IO Unit := do
  let (raw, proof) ← sample "examples/box" "examples/cover"
  let [model, tree] := proof.splitOn "cover" | throw (IO.userError "expected cover")
  let test := fun name data tail want => expect name data (data ++ model ++ tail) want
  let box := "-5/6 5/6 -5/6 5/6 -5/6 5/6"
  let upper := "upper 101/10 1 1"
  let point := "point 1/2 0 0"
  let x : Point Rat := ⟨1/2,0,0⟩
  let full := raw.replace box "-1 1 -1 1 -1 1"
  let tight := raw.replace upper "upper 2522519/250000 1 1"
  let range := raw.replace upper "upper 101/10 1 2"
  let face := raw.replace box "0 1/2 0 1/2 0 0"
  let single := raw.replace box "1/2 1/2 0 0 0 0"
  let root := "cover leaf"
  expect "noisy cube" raw (← IO.FS.readFile "examples/cover") .accept
  test "root needs subdivision" raw root .incomplete
  test "genuine straddle" range ("straddle 1/2 0 0" ++ tree) (.unresolved x)
  test "false upper endpoint failure" raw ("straddle 1/2 0 0" ++ tree) .reject
  let wide := raw.replace upper "upper 100 1 1000"
  let straddle := "straddle 1/2 0 0 leaf"
  test "supported straddle" (wide.replace box "-1/2 1/2 -1/2 1/2 -1/2 1/2") straddle (.unresolved x)
  test "unsupported corners block straddle" (wide.replace box "-1 1 -1 1 -1 1") straddle .incomplete
  test "unsupported corner" full "point 1 1 1" (.unsupported ⟨1,1,1⟩)
  test "outside observed range" (raw.replace box "-1 1 0 2 0 1") root .outside
  test "outside witness" raw "point 1 1 1" .reject
  test "unique peak clears" (tight.replace box "1/2 1/2 0 0 0 0") root .accept
  test "false counterexample" tight point .reject
  test "nearby supported point does not clear" tight "point 499/1000 0 0" (.uncleared ⟨499/1000,0,0⟩)
  test "uncleared for every multiplier" (raw.replace upper "upper 1009/100 1 2") point (.uncleared x)
  let ridge := (raw.replace "31/4" "39/4").replace "35/4" "39/4" |>.replace "27/4" "31/4"
  let line := (ridge.replace upper "upper 2523/250 1 1").replace box "1/2 1/2 0 1 0 0"
  let tied := model.replace "-1 -1 -1" "-1 0 0"
  let start := line.replace "1/2 1/2 0 1 0 0" "1/2 1/2 0 0 0 0"
  expect "ridge start clears" start (start ++ tied ++ root) .accept
  expect "ridge cover cannot pass" line (line ++ tied ++ root) .incomplete
  expect "tied maximum does not clear" line (line ++ tied ++ "point 1/2 1 0") (.uncleared ⟨1/2,1,0⟩)
  test "fixed factor and support equality" (face.replace "0 1/2 0 1/2" "0 1 0 1" |>.replace upper
    "upper 12 1 1") root .accept
  test "non-midpoint cut" (face.replace upper "upper 12 1 1") "cover split B 1/3 leaf leaf" .accept
  test "negative margin despite positive square" (single.replace upper "upper 1 1 1") root .incomplete
  test "wrong side witness" (single.replace upper "upper 1 1 1") point (.uncleared x)
  test "lower passes" (single.replace upper "lower 99/10 1 1") root .accept
  test "lower too close" (single.replace upper "lower 991/100 1 1") point (.uncleared x)
  test "negative multiplier" (raw.replace upper "upper 11 -1 2") root .reject
  test "reversed multiplier" (raw.replace upper "upper 11 2 1") root .reject
  test "reversed axis" (raw.replace box "0 1 1 0 -1 1") root .reject
  test "missing limit" (raw.replace upper "none") root .reject
  test "split fixed axis" single "cover split C 0 leaf leaf" .reject
  test "outside cut" raw "cover split B 1 leaf leaf" .reject
  test "missing child" raw "cover split A 0 leaf" .reject
  test "extra child" raw "cover leaf leaf" .reject
  test "injected leaf bound" raw "cover leaf 0" .reject
  test "reordered axes" (raw.replace "A coded" "B coded") point .reject
  test "stale degrees of freedom" (raw.replace "one-new 5" "one-new 6") point .reject
  test "wrong target" (raw.replace "one-new" "mean") point .reject
  test "mutated row and matching echo" (raw.replace "77/8" "39/4") root .reject
  for (name,a,b) in [("unit","g/L","mg/L"),("revision","r1","r2"),("limit","101/10","11"),
      ("box","5/6","1"),("factor unit","A coded","A raw"),("measurement","77/8","79/8")] do
    expect name raw ((raw.replace a b) ++ proof) .reject
  for (name,a,b) in [("stale inverse","16 0","17 0"),("wrong scale","48","0"),
      ("changed coefficient","39/4 1","39/4 0"),("false noiseless fit","1/160","0"),
      ("inflated maximum","3/4","2"),("invalid rational","1/160","1/0")] do
    expect name raw (raw ++ model.replace a b ++ root) .reject
  let exact := single.replace "77/8" "39/4" |>.replace "79/8" "39/4"
  let zero := model.replace "1/160" "0"
  let equal := exact.replace upper "upper 10 0 1000"
  expect "zero noise equality" equal (equal ++ zero ++ point) (.uncleared x)
  let small := exact.replace upper "upper 1000001/100000 0 1000"
  expect "zero noise narrow pass" small (small ++ zero ++ root) .accept

private def coupled : IO Unit := do
  let (data, proof) ← sample "examples/asymmetric" "examples/coupled"
  expect "cross terms and asymmetric Gram" data (← IO.FS.readFile "examples/coupled") .accept
  let low := data.replace "39/4" "77/8"
  expect "coupled point does not clear" low (low ++ proof.replace "cover leaf" "point 1/2 -1/2 1/2")
    (.uncleared ⟨1/2,-1/2,1/2⟩)
  let falseH := proof.replace "15/16" "199/256"
  expect "first training leverage is not maximal" data (data ++ falseH) .reject
  let some r := parse boxRequest (tokens data) | throw (IO.userError "bad example")
  let some c := parse boxProof (tokens proof) | throw (IO.userError "bad proof")
  let d : Rat := -1099511627776
  let shifted := shiftStudy d r.study
  let claim := shiftModel d c.model
  unless boxCheck shifted claim c.exhibit = .accept do throw (IO.userError "shifted pass")
  unless boxCheck shifted {claim with variance := 0} c.exhibit = .reject do
    throw (IO.userError "shifted zero variance")
  IO.println "large response shift: accept, false zero rejected"

#eval noisy
#eval coupled
