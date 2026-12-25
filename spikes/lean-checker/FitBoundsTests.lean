import Lean
import FitBounds

open Spike Spike.Linear

private def x : Vec 6 Rat := (#v[-1, -1, 0, 0, 1, 1]).get
private def X : Mat 6 3 Rat := fun i => (#v[1, x i, x i * x i]).get
private def y : Vec 6 Rat := (#v[21/10, 23/10, 4, 44/10, 31/10, 3]).get

-- The inverse Cholesky factor rounded to three decimals, and coefficients off by about 0.01.
private def U : Mat 3 3 Rat :=
  (#v[(#v[51/125, 0, -577/1000]).get, (#v[0, 1/2, 0]).get, (#v[0, 0, 433/500]).get]).get
private def b : Vec 3 Rat := (#v[421/100, 41/100, -39/25]).get
private def k : Rat := 21/10000
private def S : Interval := ⟨1049939/10000000, 1050091/10000000⟩

private def effect : Query 3 := ⟨(#v[0, 1, 1]).get, ⟨-115016/100000, -1149907/1000000⟩⟩
private def mean : Query 3 := ⟨(#v[1, 1/2, 1/4]).get, ⟨40187/10000, 401886/100000⟩⟩

theorem fit_accepted : fitCheck X U y b k S [effect, mean] = true := by decide +kernel

-- The exact solution, found by elimination outside Lean, has zero gradient and lies in every enclosure.
private def best : Vec 3 Rat := (#v[21/5, 17/40, -63/40]).get
private def within (v : Rat) (I : Interval) : Bool := decide (I.lo ≤ v ∧ v ≤ I.hi)
#guard ∀ j, gradient X y best j = 0
#guard rss X y best = 21/200 && within (21/200) S
#guard [effect, mean].all fun a => within (dot a.q best) a.value

-- The stored prediction 4.025 is itself outside the accepted enclosure of the exact 4.01875.
#guard !within (dot mean.q b) mean.value
#guard !fitCheck X U y b k S [⟨mean.q, ⟨4024/1000, 4026/1000⟩⟩]

private def moved (I : Interval) (lo hi : Rat) : Interval := ⟨I.lo + lo, I.hi - hi⟩

-- Each end is needed: moving any one inward past its error bound is refused.
#guard !fitCheck X U y b k (moved S (1/10000000) 0) []
#guard !fitCheck X U y b k (moved S 0 (1/10000000)) []
#guard [effect, mean].all fun a =>
  !fitCheck X U y b k S [{ a with value := moved a.value (1/100000) 0 }] &&
  !fitCheck X U y b k S [{ a with value := moved a.value 0 (1/100000) }]
#guard !fitCheck X U y b k S [effect, { mean with value := effect.value }]

-- The error of the factor cannot be understated, and a factor at the limit 1 is refused.
#guard covarianceError X U = 127/62500
#guard fitCheck X U y b (127/62500) S [effect, mean] && !fitCheck X U y b (126/62500) ⟨0, 1⟩ []
#guard !fitCheck X U y b 1 ⟨0, 1⟩ [] && !fitCheck X (fun _ _ => 0) y b 1 ⟨0, 1⟩ []

private def bump {m : Nat} (v : Vec m Rat) (i : Fin m) (d : Rat) : Vec m Rat :=
  fun j => v j + if i = j then d else 0

-- A changed coefficient, response, design entry or factor entry breaks the stored claim.
#guard ∀ j : Fin 3, ∀ s : Fin 2, let d : Rat := if s = 0 then 1/10 else -1/10
  !fitCheck X U y (bump b j d) k S [] && (∀ i, !fitCheck X U (bump y i d) b k S []) &&
  (∀ i, !fitCheck (fun r => if r = i then bump (X r) j d else X r) U y b k S []) &&
  ∀ i, !fitCheck X (fun r => if r = i then bump (U r) j d else U r) y b k S []

-- However poor the coefficients, the narrowest accepted enclosure still contains the exact minimum.
#guard ∀ j : Fin 3, [1/1000, 1/10, 1, 1000].all fun (d : Rat) =>
  let c := bump b j d
  let I := residualInterval X U y c k
  within (21/200) I && fitCheck X U y c k I [] && I.hi - I.lo ≤ 5 * k * (rss X y c - 21/200)

-- An exact factor leaves no uncertainty: both ends and every query equal the exact values.
private def one : Mat 2 2 Rat := fun i j => if i = j then 1/2 else 0
private def two : Mat 4 2 Rat := fun i => (#v[1, if i.val < 2 then -1 else 1]).get
private def z : Vec 4 Rat := (#v[0, 2, 2, 4]).get
#guard residualInterval two one z (fun _ => 17) 0 = ⟨4, 4⟩
#guard fitCheck two one z (fun _ => 17) 0 ⟨4, 4⟩ [⟨(#v[1, 1]).get, ⟨3, 3⟩⟩, ⟨(#v[0, 2]).get, ⟨2, 2⟩⟩]
#guard !fitCheck two one z (fun _ => 17) 0 ⟨4, 4⟩ [⟨(#v[1, 1]).get, ⟨3, 4⟩⟩, ⟨(#v[0, 2]).get, ⟨1, 1⟩⟩]

-- Dependent columns never pass.
#guard [0, 1/2, 1].all fun (a : Rat) => [-1, 0, 1/3].all fun (c : Rat) => [0, 1/2, 1].all fun (k : Rat) =>
  !fitCheck (fun _ _ => 1 : Mat 4 2 Rat) (fun i j => if i = j then a else c) z (fun _ => 0) k ⟨0, 1000⟩ []

-- Checking raw responses directly gives the answer the centered check gives, for every origin.
#guard [-4, 1/3, 1000000007/1000].all fun (o : Rat) =>
  let raw (a : Query 3) : Query 3 := ⟨a.q, ⟨a.value.lo + a.q 0 * o, a.value.hi + a.q 0 * o⟩⟩
  fitCheck X U (fun i => y i + o) (bump b 0 o) k S [raw effect, raw mean] &&
  !fitCheck X U (fun i => y i + o) b k S []

/-- The accepted claim, read for responses measured from any origin. -/
theorem fit_for_every_origin (o : Rat) (c : Vec 3 Rat) (h : LeastSquares X (fun i => y i + o) c) :
    (S.lo ≤ rss X (fun i => y i + o) c ∧ rss X (fun i => y i + o) c ≤ S.hi) ∧
    mean.value.lo ≤ dot mean.q c - o ∧ dot mean.q c - o ≤ mean.value.hi := by
  obtain ⟨residual, query⟩ := fitCheck_centered rationals fit_accepted 0 (fun _ => rfl) o h
  have := query mean (by simp)
  have unscaled : rationals.cast (mean.q 0) * o = o := Rat.one_mul o
  rw [unscaled] at this
  exact ⟨residual, this⟩

theorem fit_has_solution : ∃ c, LeastSquares X y c :=
  let ⟨c, h, _⟩ := covarianceCheck_solution rationals ((fitCheck_iff ..).mp fit_accepted).1 y
  ⟨c, h⟩

open Lean in
run_elab do
  for thm in [``excess_identity, ``residual_error, ``query_error, ``fit_error_attained,
              ``covarianceCheck_fit, ``covarianceCheck_solution, ``fitCheck_sound,
              ``fitCheck_centered, ``residualInterval_least, ``fit_accepted, ``fit_for_every_origin,
              ``fit_has_solution] do
    for ax in ← collectAxioms thm do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{thm} depends on unexpected axiom {ax}"
