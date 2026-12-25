import Lean
import StableSupport

open Lean.Grind Std Spike Spike.Linear

private def diagonal {R : Type} [CommRing R] (a b : R) : Mat 2 2 R :=
  fun i j => unit i j * if i = 0 then a else b

/-- The comparison error is attained for every `m`, `u` and `v`. Swapping `a` and `b` negates `k` and
keeps the factor and both rows, so the exact difference `D` can be on either side of zero whenever
`T² < k²(T² + 4m·det)`. -/
theorem comparison_error_attained {R : Type} [CommRing R] {a b c d : R} (sum : a*a + b*b = 2)
    (hc : a*a*c = 1) (hd : b*b*d = 1) (m u v : R) :
    let k := a*a - 1
    let V := factorCovariance (unit : Mat 2 2 R)
    let q : Vec 2 R := fun i => unit 1 i * v
    let x : Vec 2 R := fun i => unit 0 i * u
    let T := V q q - m * V x x
    let D := leverage (diagonal c d) q - m * leverage (diagonal c d) x
    let W := V q q + m * V x x
    RightInverse (diagonal a b) (diagonal c d) ∧ defect (diagonal a b) unit = diagonal k (-k) ∧
      T - (1-k*k)*D = -k * W ∧ T*T + 4*m*(V q q * V x x - V q x * V q x) = W*W := by
  refine ⟨fun z => funext fun i => ?_, funext fun i => funext fun j => ?_, ?_, ?_⟩
  · match i with
    | 0 | 1 => simp [mv, gram, tr, dot, total, unit, diagonal]; grind
  · match i, j with
    | 0, 0 | 0, 1 | 1, 0 | 1, 1 => simp [defect, matmul, gram, tr, dot, total, unit, diagonal]; grind
  · simp [factorCovariance, leverage, mv, tr, dot, total, unit, diagonal]; grind
  · simp [factorCovariance, mv, tr, dot, total, unit]; grind

private def pair (a b : Rat) : Vec 2 Rat := fun j => if j = 0 then a else b
private def exactly (X : Mat n p Rat) (U : Mat p p Rat) (k s : Rat) (q : Vec p Rat) :=
  support X U k s (.exact X U q)
private def tiny : Rat := 1/10^30

-- Two designs share the factor, its error bound, the query and the tested row of largest factor
-- value. The query is inside one region and outside the other.
private def design (a b : Nat) : Mat (a+b) 2 Rat := fun i => if i.val < a then pair 0 (1/2) else pair (1/4) 0
private def outcome (a b : Nat) (D : Inverse 2) : Bool × Bool × Bool × Support :=
  let X := design a b
  let q := pair (1/2) 0
  (covarianceCheck X unit (1/4), gramCheck X D,
    decide (leverage D.matrix q ≤ largest fun i => leverage D.matrix (X i)),
    exactly X unit (1/4) 0 q)
#guard outcome 3 20 ⟨15, fun i j => if i = j then if i = 0 then 12 else 20 else 0⟩ =
  (true, true, true, .unresolved)
#guard outcome 5 12 ⟨15, fun i j => if i = j then if i = 0 then 20 else 12 else 0⟩ =
  (true, true, false, .unresolved)

-- Both rows of this design have leverage one, and the row tests hold with equality.
private def tight : Mat 2 2 Rat := diagonal (7/5) (1/5)
private def between (test : Rat → Rat → Interval → Interval → Rat → Bool) (q x : Vec 2 Rat) : Bool :=
  let Q := RowQuery.exact (fun _ : Fin 1 => x) unit q
  test (24/25) 1 Q.value (Q.cross 0) (dot x x)
#guard covarianceCheck tight unit (24/25)
#guard !covarianceCheck tight unit (24/25 - tiny)
#guard between rowWithin (pair 0 (1/5)) (pair (7/5) 0)
#guard !between rowWithin (pair 0 (1/5 + tiny)) (pair (7/5) 0)
#guard !between rowBeyond (pair (7/5) 0) (pair 0 (1/5))
#guard between rowBeyond (pair (7/5 + tiny) 0) (pair 0 (1/5))

-- A two-level factorial with interaction. Every tested row has leverage one.
private def corner (a b : Rat) : Vec 4 Rat := fun
  | 0 => 1 | 1 => a | 2 => b | 3 => a*b
private def factorial : Mat 4 4 Rat := fun
  | 0 => corner (-1) (-1) | 1 => corner 1 (-1) | 2 => corner (-1) 1 | 3 => corner 1 1
private def factor (u : Rat) : Mat 4 4 Rat := fun i j => unit i j * ((1+u)/2)

-- An exact factor decides both sides of the boundary, which belongs to the region.
#guard exactly factorial (factor 0) 0 (21/200) (corner (11/10) 1) = .within
#guard exactly factorial (factor 0) 0 (21/200 - tiny) (corner (11/10) 1) = .beyond

private def k : Rat := 1/10^8
private def s : Rat := 1/10^9
private def U := factor (4/10^9)
#guard covarianceCheck factorial U k
#guard ∀ i, exactly factorial U k s (factorial i) = .within
#guard ∀ i, exactly factorial U k 0 (factorial i) = .within
#guard exactly factorial U k s (corner 0 0) = .within
#guard exactly factorial U k s (corner (1 + 1/10^12) 1) = .within
#guard exactly factorial U k 0 (corner (1 + 1/10^12) 1) = .unresolved
#guard exactly factorial U k s (corner (1 + 1/10^8) 1) = .unresolved
#guard exactly factorial U k s (corner (1 + 1/10^6) 1) = .beyond
-- Bounding the two leverages separately cannot place a tested row in the region at these tolerances.
#guard ¬ (1+k) * factorCovariance U (factorial 3) (factorial 3) ≤
  (1+s) * (1-k) * factorCovariance U (factorial 3) (factorial 3)

-- Reported values of a tested row, off by at most `r`.
private def reported (s r : Rat) : Support :=
  support factorial U k s (.rounded (factorCovariance U (factorial 3) (factorial 3) + r)
    (fun i => factorCovariance U (factorial 3) (factorial i) - r) r)
#guard reported s (1/10^15) = .within
#guard reported 0 (1/10^15) = .unresolved
#guard reported s (1/10^8) = .unresolved

-- Nearly collinear binary64 codes of runs (2, 19999998), (5, 50000003), (7, 70000001), (0, 4), (0, 0)
-- and (5, 50000000), with a rounded inverse factor. Run 3 has the largest leverage.
private def collinear : Mat 6 3 Rat :=
  let a : Rat := 7720456504063707/2^54
  fun
  | 0 => row (-a) (-3860228840257103/2^53) | 1 => row a (3860228840257103/2^53) | 2 => row 1 1
  | 3 => row (-1) (-4503599112673403/2^52) | 4 => row (-1) (-1) | 5 => row a (7720456136422927/2^54)
where row (a b : Rat) : Vec 3 Rat := fun | 0 => 1 | 1 => a | 2 => b
private def collinearFactor : Mat 3 3 Rat := fun
  | 0 => fun | 0 => 3677173697615391/2^53 | 1 => 7340025380868997/2^57 | 2 => -3621703380866917/2^55
  | 1 => fun | 0 => 0 | 1 => 4816891656195279/2^53 | 2 => -1873758775367/2^18
  | 2 => fun | 0 => 0 | 1 => 0 | 2 => 1918729017865745/2^28
#guard covarianceCheck collinear collinearFactor k
#guard ∀ i, exactly collinear collinearFactor k s (collinear i) = .within
#guard exactly collinear collinearFactor k s (fun | 0 => 1 | 1 => -1 | 2 => 1) = .beyond

-- A rejected factor, a negative slack and an empty design decide nothing.
#guard exactly factorial U s s (corner 0 0) = .unresolved
#guard exactly factorial (fun _ _ => 0) 1 s (corner 0 0) = .unresolved
#guard exactly factorial U k (-s) (corner 0 0) = .unresolved
#guard exactly (n := 0) (p := 0) (fun i => i.elim0) (fun i => i.elim0) 0 0 (fun i => i.elim0) = .unresolved

open Lean in
run_elab do
  for decl in [``comparison_error, ``comparison_error_attained, ``row_sound, ``support_tested,
      ``support_inverse, ``support_sound, ``support_exact_sound] do
    for ax in ← collectAxioms decl do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "Unexpected dependency {ax}"
