import Main
open Spike

private def expect (name raw cert : String) (expected : Verdict) : IO Unit := do
  let got := verify raw cert
  unless got = expected do
    throw (IO.userError s!"{name}: expected {repr expected}, got {repr got}")
  IO.println s!"{name}: {repr got}"

private def battery : IO Unit := do
  let p ← IO.FS.readFile "examples/problem"
  let good ← IO.FS.readFile "examples/optimum"
  let fault ← IO.FS.readFile "examples/midpoint"
  expect "optimum" p good .accept
  expect "midpoint, correct witness score" p fault .reject
  expect "midpoint, tangent at maximizer" p (fault.replace "leaf 0" "leaf 1/2") .reject
  expect "midpoint, honest upper" p (fault.replace "0 39/4\nleaf 0 0 0 39/4"
    "0 39/4\nleaf 1/2 0 0 10") .reject
  expect "moved witness" p (good.replace "witness 1/2" "witness 0") .reject
  expect "changed score" p (good.replace "0 10\nsplit" "0 11\nsplit") .reject
  expect "understated left bound" p (good.replace "0 39/4" "0 9") .reject
  expect "understated right bound" p (good.replace "leaf 1/2 0 0 10" "leaf 1/2 0 0 9") .reject
  expect "missing right" p (good.replace "leaf 1/2 0 0 10" "") .reject
  expect "missing left" p (good.replace "leaf 0 0 0 39/4" "") .reject
  expect "trailing child" p (good ++ "leaf 0 0 0 10") .reject
  expect "extra field" (p ++ "log") good .reject
  expect "cut on endpoint" p (good.replace "split A 0" "split A -1") .reject
  expect "cut outside" p (good.replace "split A 0" "split A 2") .reject
  expect "zero denominator" p (good.replace "1/2" "1/0") .reject
  expect "zero denominator in raw and echo" (p.replace "39/4" "39/0")
    (good.replace "39/4" "39/0") .reject
  expect "response unit" p (good.replace "g/L" "mg/L") .reject
  expect "factor unit" p (good.replace "B coded" "B kg") .reject
  expect "stale revision" (p.replace "r1" "r2") good .reject
  expect "axis order in both" (p.replace "A coded B" "B coded A")
    (good.replace "A coded B" "B coded A") .reject
  expect "direction in both" (p.replace "max-v1" "min-v1") (good.replace "max-v1" "min-v1") .reject
  expect "larger domain" (p.replace "-1 1" "-2 2") good .reject
  expect "coefficient at zero coordinate" p (good.replace "1 0 0 0" "1 5 0 0") .reject
  let flat := "max-v1 r A x B y C z u 2 0 0 0 0 0 0 0 0 0 0 1 0 1 0 1 none "
  expect "outside, correct score and bound" flat (flat ++ "witness 0 0 2 2 leaf 0 0 0 2") .reject
  let full := "max-v1 m A x B y C z u 1 2 3 4 5 6 7 8 9 10 1 2 3 5 7 11 none "
  expect "ordered coefficients and axes" full (full ++ "witness 2 5 11 2098 leaf 0 0 0 2098") .accept
  let coupled := "max-v1 s A x B y C z u 0 0 0 0 1 0 0 -1 0 0 -1 1 -1 1 -1 1 none "
  let w := coupled ++ "witness 1/2 1 0 1/4 "
  let l := "leaf -1/2 0 0 1/4 "
  let r := "leaf 1/2 0 0 1/4 "
  expect "coupled, unsplit relaxation too loose" coupled (w ++ r) .reject
  expect "coupled, split" coupled (w ++ "split A 0 " ++ l ++ r) .accept
  expect "coupled, duplicated left" coupled (w ++ "split A 0 " ++ l ++ l) .reject
  expect "nested, all axes" coupled
    (w ++ "split A 0 split B 1/3 " ++ l ++ l ++ "split C -2/3 " ++ r ++ r) .accept
  let test := fun (name limit : String) (result : Verdict) =>
    expect name (p.replace "none" limit) (good.replace "none" limit) result
  test "upper strict" "upper 12 1 1 0 2" .accept
  test "lower strict" "lower 8 1 1 0 2" .accept
  test "equality" "upper 12 1 1 3 3" .reject
  test "all fail" "upper 12 1 1 4 7" .reject
  test "negative margin" "upper 7 1 1 0 0" .reject
  test "zero width positive margin" "lower 9 2 0 0 3" .accept
  test "zero width zero margin" "lower 10 2 0 0 3" .reject
  test "negative t" "upper 12 -1 1 0 0" .reject
  test "negative s" "upper 12 1 -1 0 0" .reject
  test "negative h" "upper 12 1 1 -1 0" .reject
  test "reversed enclosure" "upper 12 1 1 3 0" .reject
  test "straddles" "lower 8 1 1 2 4" .unresolved
  test "touches equality at worst endpoint" "upper 12 1 1 0 3" .unresolved
  test "just above, nonunit multipliers"
    "upper 12000000000000000000000000000001/1000000000000000000000000000000 2 1/2 3 3" .accept
  test "just below"
    "upper 11999999999999999999999999999999/1000000000000000000000000000000 2 1/2 3 3" .reject
  let upper := p.replace "none" "upper 12 1 1 0 2"
  expect "weakened limit" upper (good.replace "none" "upper 13 1 1 0 2") .reject
  expect "removed limit" upper good .reject
  expect "narrowed enclosure" upper (good.replace "none" "upper 12 1 1 0 1") .reject
  expect "fault before uncertainty" (p.replace "none" "upper 12 1 1 0 5")
    (fault.replace "none" "upper 12 1 1 0 5") .reject

#eval battery
