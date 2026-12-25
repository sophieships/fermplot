import Lean
import EfficiencyMain

open Spike Spike.Linear

/-! One factor at -1, 0, 1. The proposal runs 0 and 1, so its inverse information is [1 -1; -1 2].
The slope bound is 2/(2*9) = 1/9 and the prediction bound is 7/(2*30) = 7/60. -/

private def runs := "free 1 0 free 1 1 "
private def pool := "1 -1 1 0 1 1 "
private def slope (runs pool bound : String) (c : Nat := 3) (revision := "v1") : String :=
  s!"target-efficiency-v1 {revision} 2 2 {c} {runs}{pool}1 {bound}"
private def mean (runs pool bound : String) (c : Nat := 3) : String :=
  s!"prediction-efficiency-v1 v1 2 2 {c} {runs}{pool}3 1 -1 1 0 1 1 {bound}"

private def accepts (raw proof : String) : Bool := planAnswer raw (raw ++ " " ++ proof) = "accept"

private def inverse := "1 1 -1 -1 2 "

-- The largest binary64 numbers at or below 1/9 and 7/60, as Python writes them, then the next ones.
#guard (2^56 / 9 : Nat) = 8006399337547548 ∧ (7 * 2^56 / 60 : Nat) = 8406719304424925
#guard accepts (slope runs pool "2001599834386887/18014398509481984") (inverse ++ "9")
#guard !accepts (slope runs pool "8006399337547549/72057594037927936") (inverse ++ "9")
#guard accepts (mean runs pool "8406719304424925/72057594037927936") (inverse ++ "30")
#guard !accepts (mean runs pool "4203359652212463/36028797018963968") (inverse ++ "30")

-- The exact ratios are accepted, and nothing above them is.
#guard accepts (slope runs pool "1/9") (inverse ++ "9") && accepts (mean runs pool "7/60") (inverse ++ "30")
#guard !accepts (slope runs pool "1000000000000000000001/9000000000000000000000") (inverse ++ "9")
#guard accepts (slope runs pool "0") (inverse ++ "9") && !accepts (slope runs pool "-1/9") (inverse ++ "9")

private def line : Mat 3 2 Rat := fun i j => if j = 0 then 1 else (i.val : Rat) - 1
private def chosen : Mat 2 2 Rat := fun i j => if j = 0 then 1 else (i.val : Rat)
private def exactInverse : Inverse 2 := ⟨1, fun i j => if i ≠ j then -1 else if i = 0 then 1 else 2⟩
#guard targetBound chosen (fun _ => true) line 1 exactInverse = 1/9
#guard predictionBound chosen (fun _ => true) line line exactInverse = 7/60

-- Any positive multiple of the inverse is a valid certificate.
#guard accepts (slope runs pool "1/9") "3 3 -3 -3 6 81"
#guard ["1 2 -1 -1 2 9", "1 1 0 -1 2 9", "1 1 -1 0 2 9", "1 1 -1 -1 3 9", "2 1 -1 -1 2 9", "1 1 1 1 2 9",
  "-1 -1 1 1 -2 9", "0 0 0 0 0 0", "1 1/1 -1 -1 2 9", "1 1 -1 -1 2", "1 1 -1 -1 2 9 0", ""].all fun proof =>
    !accepts (slope runs pool "1/9") proof && !accepts (slope runs pool "0") proof

-- The peak may be too large only when the bound leaves room for it.
#guard !accepts (slope runs pool "0") (inverse ++ "8999999999/1000000000")
#guard !accepts (slope runs pool "1/9") (inverse ++ "10") && accepts (slope runs pool "1/10") (inverse ++ "10")

-- A pool row at -2 raises the peak to 25, so the old claim fails with the old peak and with the new.
#guard ["9", "25"].all fun peak => !accepts (slope runs "1 -2 1 0 1 1 " "1/9") (inverse ++ peak)
#guard accepts (slope runs "1 -2 1 0 1 1 " "1/25") (inverse ++ "25")
-- Without the row at 0 the pool no longer holds the first free run.
#guard !accepts (slope runs "1 -1 1 1 " "1/9" 2) (inverse ++ "9")
#guard accepts (slope "fixed 1 0 free 1 1 " "1 -1 1 1 " "1/9" 2) (inverse ++ "9")

-- Holding the first run fixed raises the bound to 2/(1 + 9). Freeing it again must lose that claim.
#guard accepts (slope "fixed 1 0 free 1 1 " pool "1/5") (inverse ++ "9")
#guard !accepts (slope runs pool "1/5") (inverse ++ "9")

private def good := slope runs pool "1/9"
private def submitted := good ++ " " ++ inverse ++ "9"

-- A certificate is tied to every token of its problem, including the revision and the flags.
#guard planAnswer good submitted = "accept"
#guard [slope runs pool "1/9" (revision := "v2"), slope runs pool "1/10", slope runs pool "2/18",
  slope "fixed 1 0 free 1 1 " pool "1/9", slope runs "1 0 1 -1 1 1 " "1/9", mean runs pool "1/9", good ++ " 1",
  ""].all fun raw => planAnswer raw submitted = "reject"
#guard ["", inverse ++ "9", good, good ++ " " ++ submitted].all fun cert => planAnswer good cert = "reject"

private def reads (raw : String) : Bool := (parse readPlan (tokens raw)).isSome

#guard reads good && reads (mean runs pool "7/60")
#guard ["", "target-efficiency-v1", "efficiency-v1 v1 1 1 1 free 1 1 0 1", "target-efficiency-v1 v1 1 1 1 held 1 1 0 1",
  "target-efficiency-v1 v1 1 1 1 free 1 1 1 1", "target-efficiency-v1 v1 1 1 1 free 1 1 -1 1",
  "target-efficiency-v1 v1 0 1 1 1 0 1", "target-efficiency-v1 v1 1 1 0 free 1 0 1",
  "prediction-efficiency-v1 v1 1 1 1 free 1 1 0 1", good ++ " 0", slope runs pool "0.1", slope runs pool "1/0",
  slope runs pool "1e-1", slope runs pool "nan"].all fun raw => !reads raw

#guard filePairs ["a", "b", "c", "d"] = some [("a", "b"), ("c", "d")] ∧ filePairs ["a", "b", "c"] = none

/-- `accept` unfolded over the rationals: `w` spreads at most the free run count over the pool. -/
example (raw cert : String) (ok : planAnswer raw cert = "accept") :
    ∃ a, parse readPlan (tokens raw) = some a ∧ ∃ v,
      Variance (gram (liftM rationals.cast a.design)) (liftM rationals.cast a.rows) v ∧
      ∀ w : Vec a.c Rat, (∀ x, 0 ≤ w x) → total w ≤ units a.free → ∀ v',
        Variance (info (held (liftM rationals.cast a.design) a.free) (liftM rationals.cast a.pool) w)
          (liftM rationals.cast a.rows) v' → rationals.cast a.bound * v ≤ v' := by
  obtain ⟨a, parsed, _, v, own, least⟩ := planAnswer_sound rationals raw cert ok
  exact ⟨a, parsed, v, own, fun w nonneg mass => least _ ⟨w, nonneg, mass, rfl⟩⟩

#print axioms planAnswer_sound

open Lean in
run_elab do
  for decl in [``planAnswer_sound, ``planAnswer_iff, ``verifyPlan_sound, ``judgePlan_sound,
      ``efficiency_sound, ``efficiencyCheck_iff, ``predictionBound_sound, ``targetBound_sound,
      ``proposal_feasible, ``dual_bound, ``variance_unique] do
    for ax in ← collectAxioms decl do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{decl} depends on unexpected axiom {ax}"
