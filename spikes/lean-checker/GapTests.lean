import GapVerify
open Spike Spike.Linear

private def cube : Box := ⟨⟨-1, 1⟩, ⟨-1, 1⟩, ⟨-1, 1⟩⟩

-- With no change the gap is exactly x² + y² + z².
private def changed (i j : Fin 10) (v : Rat) : Mat 10 10 Rat := fun r c =>
  (if r ≠ c then 0 else if r = 0 then 1 else if r.val ≤ 3 then -1 else 0) + if r = i ∧ c = j then v else 0

private def rejects (i j : Fin 10) (v : Rat) (x : Point Rat) : Bool :=
  let B := changed i j v
  !gapBound B 1 cube 1 && Inside id cube x && 1 - leverage B (features x) < normSq x

-- Every matrix entry can break the bound. The point shows that each rejected bound is false.
#guard gapBound (changed 0 0 0) 1 cube 1
#guard ∀ i j, rejects i j 1 ⟨1, 1, 1⟩
#guard rejects 0 1 (-1) ⟨-1, 1, 1⟩ && rejects 1 2 (-1) ⟨1, -1, 1⟩ && rejects 1 4 (-1) ⟨1, -1, 1⟩

private def expect (name raw cert : String) (want : Bool) : IO Unit := do
  unless verifyGap raw cert = want do throw (IO.userError s!"{name}: expected {want}")
  IO.println s!"{name}: {if want then "accept" else "reject"}"

private def sample (raw cert sep : String) : IO (String × String) := do
  let data ← IO.FS.readFile raw
  let proof := ((← IO.FS.readFile cert).drop data.length).toString
  let model :: _ := proof.splitOn sep | throw (IO.userError "expected a model")
  return (data, model)

private def box := "-1/10 1/10 -1/10 1/10 -1/10 1/10"

private def skewed : IO Unit := do
  let (raw, model) ← sample "examples/skew" "examples/gap" "gap"
  let test := fun name data m tail want => expect name data (data ++ m ++ tail) want
  let bound := "gap 33/100"
  expect "skewed edges" raw (← IO.FS.readFile "examples/gap") true
  test "one-sided box" (raw.replace box "0 1/10 -1/10 0 0 1/20") model bound true
  test "single setting" (raw.replace box "0 0 0 0 0 0") model bound true

  for plan in ["leaf", "split A 0 split B 0 leaf leaf split B 0 leaf leaf"] do
    let got := verifyBox raw (raw ++ model ++ "cover " ++ plan)
    unless got = .accept do throw (IO.userError s!"equipment cover: got {got.output.1}")
  let close := raw.replace "upper 11 2 2" "upper 10 2 2"
  unless verifyBox close (close ++ model ++ "cover leaf") = .incomplete do
    throw (IO.userError "support alone cannot prove a strict margin")
  unless verifyBox close (close ++ model ++ "point 0 0 0") = .uncleared ⟨0,0,0⟩ do
    throw (IO.userError "expected a failing margin at the supported center")
  let wide := raw.replace box "-1 1 -1 1 -1 1"
  test "wider box" wide model bound false
  unless verifyBox wide (wide ++ model ++ "point 1 1 1") = .unsupported ⟨1,1,1⟩ do
    throw (IO.userError "expected an unsupported corner")

  for k in ["1/2", "12/25", "-1", "1/0", "", "33/100 0"] do
    test s!"bound '{k}'" raw model ("gap " ++ k) false
  test "wrong certificate kind" raw model "cover leaf" false
  test "reversed axis" (raw.replace "-1/10 1/10" "1/10 -1/10") model bound false
  for (name, a, b) in [("mixed coefficient", "-278888", "-278887"),
      ("quartic coefficient", "751393", "751392"), ("xy coefficient", "16496", "0"), ("scale", "2342432", "2342433"),
      ("training maximum above", "1621/2062", "4/5"), ("training maximum below", "1621/2062", "3/4"),
      ("fitted coefficient", "39/4 1 0", "39/4 1 1"), ("residual variance", "1/40", "1/41")] do
    test s!"changed {name}" raw (model.replace a b) bound false
  for (name, a, b) in [("design point", "1 3/4 0", "1 1 0"), ("response", "147/16", "148/16")] do
    test s!"changed {name} with matching echo" (raw.replace a b) model bound false
    expect s!"changed {name} without echo" (raw.replace a b) (raw ++ model ++ bound) false

private def ordinary : IO Unit := do
  let (data, model) ← sample "examples/box" "examples/cover" "cover"
  let raw := data.replace "-5/6 5/6 -5/6 5/6 -5/6 5/6" box
  expect "ordinary edges" raw (raw ++ model ++ "gap 19/100") true
  unless verifyBox raw (raw ++ model ++ "cover leaf") = .accept do
    throw (IO.userError "ordinary equipment cover should pass")
  expect "ordinary edges with inflated maximum" raw (raw ++ model.replace "3/4" "2" ++ "gap 19/100") false

#eval skewed
#eval ordinary
