import Lean
import FitClearance

open Spike Spike.Linear

private def x : Vec 6 Rat := (#v[-1, -1, 0, 0, 1, 1]).get
private def X : Mat 6 3 Rat := fun i => (#v[1, x i, x i * x i]).get
private def y : Vec 6 Rat := (#v[21/10, 23/10, 4, 44/10, 31/10, 3]).get

-- The rounded factor and the coefficients off by about 0.01 from `FitBoundsTests`.
private def U : Mat 3 3 Rat :=
  (#v[(#v[51/125, 0, -577/1000]).get, (#v[0, 1/2, 0]).get, (#v[0, 0, 433/500]).get]).get
private def b : Vec 3 Rat := (#v[421/100, 41/100, -39/25]).get
private def k : Rat := 21/10000
private def S : Interval := ⟨1049939/10000000, 1050091/10000000⟩
private def mean : Query 3 := ⟨(#v[1, 1/2, 1/4]).get, ⟨40187/10000, 401886/100000⟩⟩

-- A bracket of the one-sided 95% Student quantile with three degrees of freedom.
private def T : Interval := ⟨23533/10000, 23534/10000⟩

private def upper := clearance X U y b k S mean .upper
private def lower := clearance X U y b k S mean .lower

theorem upper_clears : upper (4533/1000) T = .clears := by decide +kernel
theorem lower_clears : lower (3504/1000) T = .clears := by decide +kernel
#guard upper (4531/1000) T = .fails && upper 4 T = .fails
#guard lower (3507/1000) T = .fails && lower 5 T = .fails

-- The exact fit `(21/5, 17/40, -63/40)` predicts 643/160 with residual 21/200 and leverage 23/64.
-- `uncertain` covers a limit that holds and a limit that does not, so it supports neither claim.
private def exactly (limit t : Rat) : Bool :=
  let m := limit - 643/160
  decide (0 < m ∧ t*t*(21/200)*(1 + 23/64) < m*m*3)
#guard upper (45322/10000) T = .uncertain && exactly (45322/10000) T.lo && exactly (45322/10000) T.hi
#guard upper (4532/1000) T = .uncertain && !exactly (4532/1000) T.lo && !exactly (4532/1000) T.hi

-- Refused evidence never reaches a comparison.
#guard upper 100 ⟨0, 1⟩ = .invalid && upper 100 ⟨2, 1⟩ = .invalid && upper 100 ⟨-1, 1⟩ = .invalid
#guard clearance X U y b (20/10000) S mean .upper 100 T = .invalid
#guard clearance X U y b k S { mean with value := ⟨4024/1000, 4026/1000⟩ } .upper 100 T = .invalid
#guard clearance X U y b k ⟨0, 1/10⟩ mean .upper 100 T = .invalid
-- An interpolating fit has no residual degrees of freedom.
#guard fitCheck (unit : Mat 2 2 Rat) unit (fun _ => 1) (fun _ => 1) 0 ⟨0, 0⟩ [⟨fun _ => 1, ⟨2, 2⟩⟩]
#guard clearance (unit : Mat 2 2 Rat) unit (fun _ => 1) (fun _ => 1) 0 ⟨0, 0⟩ ⟨fun _ => 1, ⟨2, 2⟩⟩
  .upper 100 ⟨1, 1⟩ = .invalid

-- Equality. An exact factor, deviation 5, prediction factor 3/2 and quantile 2 put the bounds at ±15.
private def one : Mat 2 2 Rat := fun i j => if i = j then 1/2 else 0
private def two : Mat 4 2 Rat := fun i => (#v[1, if i.val < 2 then -1 else 1]).get
private def z : Vec 4 Rat := (#v[-3, 3, -4, 4]).get
private def far (v : Rat) : Query 2 := ⟨(#v[1, 2]).get, ⟨v, v⟩⟩
private def exact := clearance two one z (fun _ => 17) 0 ⟨50, 50⟩ (far 0)
#guard exact .upper 15 ⟨2, 2⟩ = .fails && exact .lower (-15) ⟨2, 2⟩ = .fails
#guard exact .upper (15 + 1/1000000) ⟨2, 2⟩ = .clears && exact .lower (-15 - 1/1000000) ⟨2, 2⟩ = .clears
#guard exact .upper (15 - 1/1000000) ⟨2, 2⟩ = .fails && exact .lower (-15 + 1/1000000) ⟨2, 2⟩ = .fails
-- The same limit with any width in the quantile is undecided from above and refuted from below.
#guard exact .upper 15 ⟨19/10, 2⟩ = .uncertain && exact .upper 15 ⟨2, 21/10⟩ = .fails

-- Zero variance: only the sign of the margin matters, and touching the limit fails.
private def flat := clearance two one (#v[0, 0, 2, 2]).get (fun _ => 17) 0 ⟨0, 0⟩ (far 3)
#guard flat .upper 3 T = .fails && flat .lower 3 T = .fails
#guard flat .upper (3 + 1/1000000) T = .clears && flat .lower (3 - 1/1000000) T = .clears
-- With an approximate factor and coefficients the residual is known only up to a small width, so a
-- limit touched exactly is undecided, and one further away than that width clears.
private def level (limit : Rat) (side : Side) : Clearance :=
  let c : Vec 3 Rat := (#v[401/100, 0, 0]).get
  let I := residualInterval X U (fun _ => 4) c k
  clearance X U (fun _ => 4) c k I ⟨mean.q, ⟨39999/10000, 40001/10000⟩⟩ side limit T
#guard level 4 .upper = .uncertain && level 4 .lower = .uncertain
#guard level (401/100) .upper = .clears && level (399/100) .lower = .clears
#guard level (399/100) .upper = .fails && level (401/100) .lower = .fails

/-- The accepted claim, read for the exact fit in any ordered extension of the rationals. -/
theorem upper_everywhere {R : Type} [Lean.Grind.CommRing R] [LE R] [LT R] [Std.IsLinearOrder R]
    [Std.LawfulOrderLT R] [Lean.Grind.OrderedRing R] (e : Embedding R) {c : Vec 3 R} {B : Mat 3 3 R}
    (inv : RightInverse (liftM e.cast X) B) {t s root : R}
    (ht : e.cast T.lo ≤ t ∧ t ≤ e.cast T.hi) (hs : 0 ≤ s) (hr : 0 ≤ root)
    (square : root*root = 1 + leverage B (liftV e.cast mean.q))
    (best : LeastSquares (liftM e.cast X) (liftV e.cast y) c)
    (var : s*s*e.cast ((6 - 3 : Nat) : Rat) = rss (liftM e.cast X) (liftV e.cast y) c) :
    dot (liftV e.cast mean.q) c + t*s*root < e.cast (4533/1000) :=
  (clearance_stored e inv ht hs hr square best var).1 upper_clears

/-- The hypotheses of `clearance_stored` can all hold: the exact case above meets them at the limit. -/
theorem boundary_attained : ∃ (c : Vec 2 Rat) (B : Mat 2 2 Rat), RightInverse two B ∧
    LeastSquares two z c ∧ 5*5*((4 - 2 : Nat) : Rat) = rss two z c ∧
    (3/2)*(3/2) = 1 + leverage B (far 0).q ∧ dot (far 0).q c + 2*5*(3/2) = 15 := by
  have inv : RightInverse two (fun i j => if i = j then 1/4 else 0) := by
    have four : gram two = fun i j => if i = j then 4 else 0 := by
      funext i j
      revert i j
      decide +kernel
    intro v
    rw [four]
    funext i
    match i with
    | 0 | 1 =>
      simp [mv, dot, total]
      grind
  refine ⟨fun _ => 0, _, inv, (leastSquares_iff inv z _).mpr ?_, ?_, ?_, ?_⟩
  · funext i
    revert i
    decide +kernel
  all_goals decide +kernel

open Lean in
run_elab do
  for thm in [``clears_iff, ``not_clears_boundary, ``clears_zero, ``clearance_eq, ``clearance_sound,
              ``clearance_prediction, ``clearance_stored, ``clearance_centered, ``decideClearance_exact, ``upper_clears,
              ``lower_clears, ``upper_everywhere, ``boundary_attained] do
    for ax in ← collectAxioms thm do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{thm} depends on unexpected axiom {ax}"
