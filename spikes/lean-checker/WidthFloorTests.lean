import Lean
import WidthFloor
open Spike Spike.Linear

-- The design has h = 1/4 at its mean row. RSS 10 on two degrees of freedom gives variance 5,
-- so 2 t s √(1 + 1/n) = 10 at t = 2, and the interval at the mean row is 3 ± 5.
private def X : Mat 4 2 Rat := fun i => (#v[1, if i.val < 2 then -1 else 1]).get
private def y : Vec 4 Rat := (#v[1, 3, 2, 6]).get
private def mid : Vec 2 Rat := (#v[1, 0]).get
private def edge : Vec 2 Rat := (#v[1, 1]).get
private def D : Inverse 2 := ⟨4, fun i j => if i = j then 1 else 0⟩
private def claim (h value : Rat) : Claim 2 := ⟨D, (#v[3, 1]).get, 10, 5, h, value⟩
private def sides (q : Vec 2 Rat) (h value lo hi : Rat) (t : Interval := ⟨2, 2⟩) :
    Verdict × Verdict :=
  (fit X y .prediction q (some ⟨.upper, hi, t⟩) (claim h value),
    fit X y .prediction q (some ⟨.lower, lo, t⟩) (claim h value))

#guard leverage D.matrix mid = 1/4 && leverage D.matrix edge = 1/2
#guard ∀ j, centroid X (1/4) j = mid j

-- Contact at both ends fails, and any wider range passes at the mean row.
#guard tooNarrow 4 (-2) 8 2 5
#guard sides mid (1/4) 3 (-2) 8 = (.reject, .reject)
#guard !tooNarrow 4 (-2001/1000) (8001/1000) 2 5
#guard sides mid (1/4) 3 (-2001/1000) (8001/1000) = (.accept, .accept)

-- Moving a range that is too narrow passes one side only.
#guard sides mid (1/4) 3 (-3) 7 = (.reject, .accept)
#guard sides mid (1/4) 3 (-1) 9 = (.accept, .reject)

-- The floor is necessary, not sufficient, at settings with more leverage.
#guard sides edge (1/2) 4 (-1001/1000) (9001/1000) = (.reject, .reject)

-- The lower critical value decides a rejection. Above it the checker can stay unresolved.
#guard !tooNarrow 4 (-2001/1000) (8001/1000) 2 5 && tooNarrow 4 (-2001/1000) (8001/1000) 3 5
#guard sides mid (1/4) 3 (-2001/1000) (8001/1000) ⟨2, 3⟩ = (.unresolved, .unresolved)

-- More runs lower the floor. Empty and reversed ranges fail, also at zero variance.
#guard tooNarrow 4 0 (99/10) 2 5 && !tooNarrow 40 0 (99/10) 2 5
#guard tooNarrow 4 1 1 0 0 && tooNarrow 4 2 1 2 5 && !tooNarrow 4 1 2 2 0
-- Inputs outside the hypotheses rule nothing out.
#guard !tooNarrow 0 0 1 2 5 && !tooNarrow 4 0 1 (-2) 5 && !tooNarrow 4 0 1 2 (-5)

-- Without a query intercept of 1 the floor is false: leverage 0 passes a range below it.
#guard tooNarrow 4 (-49/10) (49/10) 2 5
#guard sides (fun _ => 0) 0 0 (-49/10) (49/10) = (.accept, .accept)

theorem designOk : gramCheck X D := by decide +kernel
theorem narrow : tooNarrow 4 (-2) 8 2 5 := by decide +kernel
theorem widened : tooNarrow 4 (-2001/1000) (8001/1000) 2 5 = false := by decide +kernel
theorem intercept : Intercept X 0 := fun _ => rfl

theorem everyLeverage (q : Vec 2 Rat) (hq : q 0 = 1) : 1/4 ≤ leverage D.matrix q :=
  leverage_floor rationals (gram_sound rationals X D designOk) intercept hq (by decide)

theorem everySetting (q : Vec 2 Rat) (hq : q 0 = 1) (h value : Rat) :
    (sides q h value (-2) 8).1 = .reject ∨ (sides q h value (-2) 8).2 = .reject :=
  fit_rejects_narrow (c := claim h value) (t := ⟨2, 2⟩) intercept hq narrow

theorem someSetting : ∃ q z, q 0 = 1 ∧
    rss X z (beta X D.matrix z) = rss X y (beta X D.matrix y) ∧
    Above (margin .upper (8001/1000) (dot q (beta X D.matrix z))) 2
      (5*factor .prediction (leverage D.matrix q)) ∧
    Above (margin .lower (-2001/1000) (dot q (beta X D.matrix z))) 2
      (5*factor .prediction (leverage D.matrix q)) :=
  tooNarrow_sharp rationals (by decide) (by decide +kernel)
  (by decide +kernel) widened (gram_sound rationals X D designOk) intercept y

theorem touching : ∃ q z, q 0 = 1 ∧
    rss X z (beta X D.matrix z) = rss X y (beta X D.matrix y) ∧
    5/2*(5/2) = 5*factor .prediction (leverage D.matrix q) ∧
    dot q (beta X D.matrix z) - 2*(5/2) = -2 ∧ dot q (beta X D.matrix z) + 2*(5/2) = 8 :=
  contact rationals (gram_sound rationals X D designOk) intercept (by decide) y
    (by decide +kernel) (by decide +kernel)

open Lean in
run_elab do
  for thm in [``weights_predict, ``weights_sum, ``floor_identity, ``centroid_leverage,
      ``leverage_floor, ``floor_eq_iff, ``roomy_of_above, ``tooNarrow_sound, ``tooNarrow_interval,
      ``tooNarrow_sharp, ``contact, ``fit_rejects_narrow, ``fit_not_accepted, ``narrow, ``widened, ``everyLeverage,
      ``everySetting, ``someSetting, ``touching] do
    let axs ← collectAxioms thm
    logInfo m!"{thm}: {axs}"
    for ax in axs do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{thm} depends on unexpected axiom {ax}"
