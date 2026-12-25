import Lean
import CovarianceMain

open Spike Spike.Linear

private def answer (body : String) : String := (checkCovariance ("covariance-check-v1 " ++ body)).line

#guard answer "1 1 1 1 0" = "verified 0"
#guard answer "1 1 2 1/2 0" = "verified 0"

-- X = (1, 1/10000) and U = 1 put the error exactly on the limit. The third row adds 1/10⁴⁰.
#guard answer "2 1 1 1/10000 1 1/100000000" = "verified 1/100000000"
#guard answer "2 1 1 1/10000 1 99999999/10000000000000000" = "understated 1/100000000"
#guard answer "3 1 1 1/10000 1/100000000000000000000 1 1/100000000" =
  "understated 100000000000000000000000000000001/10000000000000000000000000000000000000000"
#guard answer ("3 1 1 1/10000 1/100000000000000000000 1 " ++
    "100000000000000000000000000000001/10000000000000000000000000000000000000000") =
  "over-cap 100000000000000000000000000000001/10000000000000000000000000000000000000000"

-- A claim over the limit is refused even when the error itself is within it.
#guard answer "1 1 1 1 100000001/10000000000000000" = "over-cap 0"
#guard answer "1 1 1 1 1/2" = "over-cap 0"
#guard answer "1 1 1 1 -1/100000000" = "understated 0"
#guard answer "1 1 1 0 1" = "over-cap 1"
#guard answer "1 1 1 0 99999999/100000000" = "understated 1"

-- Dependent columns never pass, whatever the factor and claim.
#guard [0, 1/2, 1, 2].all fun (a : Rat) => [-1, 0, 1/3].all fun (b : Rat) =>
  let U : Mat 2 2 Rat := fun i j => if i = j then a else b
  let check {n : Nat} (X : Mat n 2 Rat) (claim : Rat) : Bool :=
    (judgeCovariance ⟨n, 2, X, U, claim⟩).word ≠ "verified"
  [0, covarianceLimit, 1, 1000].all fun claim =>
    check (n := 3) (fun _ _ => 1) claim && check (n := 1) (fun _ j => if j = 0 then 1 else 2) claim

-- No token after the claim is read, so an input cannot carry its own limit or verdict.
#guard ["", "1", "0 1 1 1 0", "1 0 1 1 0", "1 1 1 1", "1 1 1 1 0 0", "1 1 1 1 1/2 1", "1 1 1 1 1/2 1 accept",
  "1 1 1 1 1/0", "1 1 1 1 1e-9", "1 1 1 1 0.5", "1 1 1 1 nan", "1 1 1 inf 0", "2 1 1 1 0", "1 2 1 1 0",
  "-1 1 1 1 0", "99999999999 1 1 1 0"].all fun body => answer body = "malformed"
#guard ["", "covariance-v1 1 1 1 1 0", "covariance-check-v1", "1 1 1 1 0"].all fun raw =>
  (checkCovariance raw).line = "malformed"

private def X : Mat 4 2 Rat := fun i j => if j = 0 then 1 else if i.val % 2 = 0 then 7/8 else 9/8
private def U : Mat 2 2 Rat := fun i j => if i = 0 then (if j = 0 then 1/2 else -4) else if j = 0 then 0 else 4

private def step {n p : Nat} (A : Mat n p Rat) (i : Fin n) (j : Fin p) (d : Rat) : Mat n p Rat :=
  fun r c => A r c + if r = i ∧ c = j then d else 0

private def verdict (X : Mat 4 2 Rat) (U : Mat 2 2 Rat) (claim : Rat) := (judgeCovariance ⟨4, 2, X, U, claim⟩).word

-- U is the exact inverse factor of X. A change to any single entry of either breaks the zero claim.
#guard verdict X U 0 = "verified"
#guard ∀ s : Fin 2, ∀ j : Fin 2,
  let d : Rat := if s = 0 then 1/2^52 else -1/2^52
  (∀ i, verdict (step X i j d) U 0 = "understated") ∧ ∀ i, verdict X (step U i j d) 0 = "understated"

-- Both bounds are attained, so no smaller claim could be accepted.
#guard ([1 + 1/2^30, 1 - 1/2^30] : List Rat).all fun t =>
  let one : Mat 1 1 Rat := fun _ _ => 1
  let U : Mat 1 1 Rat := fun _ _ => t
  let k := covarianceError one U
  let u : Vec 1 Rat := fun _ => 3
  let v : Vec 1 Rat := fun _ => -5
  let M := factorCovariance U u v - covariance one u v
  let gap := factorCovariance U u u - leverage one u
  (gap = k * leverage one u || gap = -k * leverage one u) &&
    M*M = k*k * (leverage one u * leverage one v) && 0 < k &&
    (judgeCovariance ⟨1, 1, one, U, k⟩).word = "verified" &&
    (judgeCovariance ⟨1, 1, one, U, k - 1/10^40⟩).word = "understated"

#guard [CovarianceAnswer.verified 0, .understated 0, .overCap 0, .malformed].map (·.code) = [0, 2, 3, 4]

example (raw : String) (ok : (checkCovariance raw).code = 0) :
    ∃ r, parse covarianceRequest (tokens raw) = some r ∧ r.claim ≤ 1 / 10^8 ∧
      ∃ B : Mat r.p r.p Rat, RightInverse r.X B ∧
        ∀ q, (1 - r.claim) * leverage B q ≤ factorCovariance r.U q q ∧
          factorCovariance r.U q q ≤ (1 + r.claim) * leverage B q := by
  obtain ⟨r, _, parsed, _, _, _, small, _, ⟨B, inv⟩, bounds⟩ :=
    checkCovariance_sound rationals raw ((verified_iff _).1.mpr ((verified_iff _).2.mp ok))
  exact ⟨r, parsed, small, B, inv, (bounds B inv).1⟩

#print axioms checkCovariance_sound
#print axioms checkCovariance_means

open Lean in
run_elab do
  for decl in [``checkCovariance_sound, ``checkCovariance_means, ``verified_iff, ``bounds_of_check] do
    for ax in ← collectAxioms decl do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{decl} depends on unexpected axiom {ax}"
