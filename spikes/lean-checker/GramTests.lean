import GramMain
open Spike Spike.Linear

private def expect (name raw cert : String) (wanted : Verdict) : IO Unit := do
  let got := verifyRows raw cert
  unless got = wanted do
    throw (IO.userError s!"{name}: expected {repr wanted}, got {repr got}")
  IO.println s!"{name}: {repr got}"

private def test (name raw proof : String) (wanted : Verdict) :=
  expect name raw (raw ++ " " ++ proof) wanted

private def fits : IO Unit := do
  let effect := "effect-v1 r u 4 2 intercept x 0 2 "
  let rows := " 1 -1 0 1 -1 2 1 1 2 1 1 4"
  let base := effect ++ "none" ++ rows
  let proof := "4 1 0 0 1 2 1 4 2 1 2"
  test "two-level contrast" base proof .accept
  test "effect variance excludes future noise" (effect ++ "lower 0 1 1" ++ rows) proof .accept
  test "insufficient contrast" (effect ++ "lower 0 2 2" ++ rows) proof .reject
  test "near singular rational design"
    "effect-v1 r u 4 2 intercept x 0 1 none 1 -1/1024 0 1 -1/1024 2 1 1/1024 2 1 1/1024 4"
    "4 1 0 0 1048576 2 1024 4 2 262144 1024" .accept
  test "lower triangle" base "4 1 0 1 1 2 1 4 2 1 2" .reject
  test "zero times identity" "effect-v1 r u 2 1 x 1 none 1 0 1 0" "0 0 0 0 0 0 0" .reject
  test "negative scale" base "-4 -1 0 0 -1 2 1 4 2 1 2" .reject
  test "noninteger matrix" base "4 1/1 0 0 1 2 1 4 2 1 2" .reject
  test "duplicate columns" (base.replace "intercept x" "x x") proof .reject
  test "saturated" "prediction-v1 r u 2 2 x z 1 0 upper 3 1 1 1 0 1 0 1 2"
    "1 1 0 0 1 1 2 0 0 1 1" .reject
  test "no columns" "effect-v1 r u 2 0 none 1 2" "1 5 5/2 0 0" .reject
  test "ragged row" (base.dropEnd 2).toString proof .reject
  test "trailing entry" base (proof ++ " 0") .reject
  expect "stale column labels" base ((base.replace "intercept x" "x intercept") ++ " " ++ proof) .reject
  test "rebuilt echo with changed X" (base.replace "1 -1 0" "1 0 0") proof .reject
  test "rebuilt echo with changed y" (base.replace "1 -1 0" "1 -1 1") proof .reject
  test "wrong contrast value" base "4 1 0 0 1 2 1 4 2 1 1999817/1000000" .reject
  let design := "prediction-v1 r u 6 3 k x xx 1 0 0 "
  let original := " 1 -1 1 3 1 -1 1 5 1 0 0 4 1 0 0 6 1 1 1 3 1 1 1 5"
  let shifted := " 1 -1 1 1099511627779 1 -1 1 1099511627781 1 0 0 1099511627780" ++
    " 1 0 0 1099511627782 1 1 1 1099511627779 1 1 1 1099511627781"
  let matrix := "4 2 0 -2 0 1 0 -2 0 3 "
  let c := matrix ++ "5 0 -1 6 2 1/2 5"
  let d := matrix ++ "1099511627781 0 -1 6 2 1/2 1099511627781"
  test "unshifted fit" (design ++ "none" ++ original) c .accept
  let swapped := "prediction-v1 r u 6 3 xx x k 0 0 1 none 1 -1 1 3 1 -1 1 5 0 0 1 4 0 0 1 6 1 1 1 3 1 1 1 5"
  let reordered := "4 3 0 -2 0 1 0 -2 0 2 "
  test "reordered design and query" swapped (reordered ++ "-1 0 5 6 2 1/2 5") .accept
  test "stale inverse after reordering" swapped (matrix ++ "-1 0 5 6 2 1/2 5") .reject
  test "stale coefficients after reordering" swapped (reordered ++ "5 0 -1 6 2 1/2 5") .reject
  test "shifted fit" (design ++ "none" ++ shifted) d .accept
  test "shifted false zero" (design ++ "none" ++ shifted) (d.replace "6 2 1/2" "0 0 1/2") .reject
  test "variance collapse" (design ++ "none" ++ shifted) (d.replace "6 2 1/2" "6 0 1/2") .reject
  test "same failed limit" (design ++ "upper 6 2 2" ++ original) c .reject
  test "translated failed limit" (design ++ "upper 1099511627782 2 2" ++ shifted) d .reject
  test "translated pass" (design ++ "upper 1099511627785 2 2" ++ shifted) d .accept
  test "quantile straddles" (design ++ "upper 1099511627785 2 3" ++ shifted) d .unresolved
  test "reversed quantile" (design ++ "upper 9 3 2" ++ original) c .reject
  test "negative quantile" (design ++ "upper 9 -1 2" ++ original) c .reject

private def contrasts : IO Unit := do
  let furnace := " furnace u 6 4 k warm hot drift4 "
  let heat := " 1 0 0 25 1 1 0 9 1 0 1 1 1 0 1 1 1 1 0 9 1 0 0 25"
  let warm := "0 1 0 0"
  let combined := "0 1 0 -16"
  let recover := "-1/2 1 1/2 0 -1/2 1/2 0 0 1/2 -1/2"
  let alias := "-25 16 24 1"
  test "heat and drift" ("identified-v1" ++ furnace ++ combined ++ heat) recover .accept
  test "heat alone" ("alias-v1" ++ furnace ++ warm ++ heat) alias .accept
  test "alias on identified" ("alias-v1" ++ furnace ++ combined ++ heat) alias .reject
  test "weights on aliased" ("identified-v1" ++ furnace ++ warm ++ heat) recover .reject
  test "dropped replicates" ("identified-v1" ++ furnace ++ combined ++ heat)
    "-1/2 1 1/2 0 -1 1 0 0 0 0" .reject
  test "non-null vector" ("alias-v1" ++ furnace ++ warm ++ heat) "-24 16 24 1" .reject
  test "zero vector" ("alias-v1" ++ furnace ++ warm ++ heat) "0 0 0 0" .reject
  let solder := " solder u 4 5 k a b ab assembly "
  let signs := " 1 -1 -1 1 1 1 -1 1 -1 -1 1 1 -1 -1 -1 1 1 1 1 1"
  test "solder sum" ("identified-v1" ++ solder ++ "0 0 0 1 1" ++ signs)
    "0 0 0 1/4 0 1/4 -1/4 -1/4 1/4" .accept
  test "omitted solder triple" ("alias-v1" ++ solder ++ "1 1 1 1 -1" ++ signs) "0 0 0 1 -1" .accept
  test "singular inverse" "effect-v1 r u 3 2 a b 1 0 none 1 1 2 1 1 2 1 1 2"
    "3 1 0 0 1 1 1 0 0 1/3 1" .reject

#eval fits
#eval contrasts

private def surfaces : IO Unit := do
  let raw ← IO.FS.readFile "examples/rows"
  let cert ← IO.FS.readFile "examples/fit"
  expect "original 15 rows" raw cert .accept
  expect "unit mismatch" raw (cert.replace "g/L" "mg/L") .reject
  expect "row mismatch" (raw.replace "27/4" "28/4") cert .reject
  expect "stale revision" raw (cert.replace "r1 " "r2 ") .reject
  let poly := "39/4 1 0 0 0 0 0 -1 -1 -1"
  let [inv, clean] := (cert.drop raw.length).toString.splitOn poly |
    throw (IO.userError "expected one fit")
  test "midpoint, honest h" raw (inv ++ poly ++ " 0 0 1/3 39/4 witness 0 0 0 leaf 0 0 0 39/4") .reject
  let other := inv ++ "39/4 0 0 0 0 0 0 -1 -1 -1 0 0 1/3 39/4 witness 0 0 0 leaf 0 0 0 39/4"
  test "valid optimum of wrong polynomial" raw other .reject
  test "same optimum on matching rows" ((raw.replace "27/4" "31/4").replace "35/4" "31/4") other .accept
  test "forged leverage" raw (inv ++ poly ++ clean.replace "229/768" "0") .reject
  test "changed coefficient at zero" raw (inv ++ "39/4 1 1 0 0 0 0 -1 -1 -1" ++ clean) .reject
  test "missing second leaf" raw (inv ++ poly ++ clean.replace "leaf 1/2 0 0 10" "") .reject
  let noisy := raw.replace "0 39/4\n 0  0  0 39/4\n 0  0  0 39/4" "0 77/8\n 0  0  0 39/4\n 0  0  0 79/8"
  let noisyCert := inv ++ poly ++ clean.replace "0 0 229/768" "1/32 1/160 229/768"
  test "noisy centers" noisy noisyCert .accept
  test "stale RSS with same beta" noisy (inv ++ poly ++ clean) .reject
  test "noisy strict pass" (noisy.replace "none" "upper 101/10 1 1") noisyCert .accept
  test "noisy lower limit" (noisy.replace "none" "lower 99/10 1 1") noisyCert .accept
  test "leverage changes result" (noisy.replace "none" "upper 1009/100 1 1") noisyCert .reject
  test "noisy straddle" (noisy.replace "none" "upper 101/10 1 2") noisyCert .unresolved
  let ridge := ((noisy.replace "31/4" "39/4").replace "35/4" "39/4").replace "27/4" "31/4"
  let limited := ridge.replace "none" "upper 2523/250 1 1"
  let tied := fun h b => inv ++ "39/4 1 0 0 0 0 0 -1 0 0 1/32 1/160 " ++ h ++
    " 10 witness 1/2 " ++ b ++ " 0 leaf 1/2 0 0 10"
  test "first maximizer passes" limited (tied "229/768" "0") .accept
  test "second maximizer is supported" ridge (tied "111/256" "1") .accept
  test "second maximizer fails the same limit" limited (tied "111/256" "1") .reject
  let asymmetric := "peak-v1 m u 15 A x B y C z 0 1/4 0 1/2 0 3/4 none " ++
    "-1 -1 0 18 -1 0 -1 19 -1 0 1 15 -1 1 0 14 0 -1 -1 20 0 -1 1 14 0 1 -1 12 0 1 1 34 " ++
    "1 -1 0 12 1 0 -1 11 1 0 1 31 1 1 0 28 0 0 0 1 0 0 0 1 0 0 0 1"
  let full := inv ++ "1 2 3 4 5 6 7 8 9 10 0 0 "
  test "ten distinct terms" asymmetric (full ++ "159/512 75/4 witness 1/4 1/2 3/4 leaf 0 0 0 75/4") .accept
  test "correct optimum outside leverage support"
    (asymmetric.replace "0 1/4 0 1/2 0 3/4" "0 1 0 1 0 1")
    (full ++ "67/48 55 witness 1 1 1 leaf 0 0 0 55") .reject

#eval surfaces
