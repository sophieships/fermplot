import Lean
import GramMain
open Spike Spike.Linear

private def two : Mat 4 2 Rat := fun i => (#v[1, if i.val < 2 then -1 else 1]).get
private def cert : Claim 2 :=
  ⟨⟨4, fun i j => if i = j then 1 else 0⟩, (#v[2,1]).get, 4, 2, 1, 2⟩
private def assess (c : Claim 2) (l : Option Threshold := none) (kind : Target := .effect) :=
  fit two (#v[0,2,2,4]).get kind (#v[0,2]).get l c

theorem fit_ok : assess cert = .accept := by decide +kernel
theorem false_zero : assess { cert with variance := 0 } = .reject := by decide +kernel
example : assess cert (some ⟨.lower,0,⟨1,1⟩⟩) = .accept := by decide +kernel
example : assess cert (some ⟨.lower,0,⟨1,2⟩⟩) = .unresolved := by decide +kernel
example : assess cert none .prediction = .reject := by decide +kernel

private def same : Mat 2 2 Rat := fun _ _ => 1
theorem identifiable : contrast same (#v[1,1]).get
    (.weights (#v[1/2,0]).get (#v[1/2,1/2]).get) = true := by decide +kernel
example : contrast same (#v[1,1]).get
    (.weights (#v[1/2,0]).get (#v[1,0]).get) = false := by decide +kernel
theorem confounded : contrast same (#v[1,-1]).get
    (.alias (#v[1,-1]).get) = true := by decide +kernel

private def points : Vec 15 (Point Rat) := (#v[
  ⟨-1,-1,0⟩, ⟨-1,0,-1⟩, ⟨-1,0,1⟩, ⟨-1,1,0⟩, ⟨0,-1,-1⟩, ⟨0,-1,1⟩, ⟨0,1,-1⟩, ⟨0,1,1⟩,
  ⟨1,-1,0⟩, ⟨1,0,-1⟩, ⟨1,0,1⟩, ⟨1,1,0⟩, ⟨0,0,0⟩, ⟨0,0,0⟩, ⟨0,0,0⟩]).get

private def study : Study 15 :=
  ⟨"r1", ⟨"coded","coded","coded"⟩, "g/L", ⟨⟨-1,1⟩,⟨-1,1⟩,⟨-1,1⟩⟩, none, points,
   (#v[27/4,27/4,27/4,27/4,31/4,31/4,31/4,31/4,35/4,35/4,35/4,35/4,39/4,39/4,39/4]).get⟩

private def matrix : Mat 10 10 Int := fun i j =>
  if i = j then (#v[16,6,6,6,12,12,12,13,13,13]).get i
  else if (i = 0 ∧ j.val ≥ 7) ∨ (j = 0 ∧ i.val ≥ 7) then -8
  else if i.val ≥ 7 ∧ j.val ≥ 7 then 1 else 0

private def optimum : Peak :=
  ⟨⟨⟨48,matrix⟩, (#v[39/4,1,0,0,0,0,0,-1,-1,-1]).get, 0,0,229/768,10⟩, ⟨1/2,0,0⟩,
   .split .a 0 (.leaf ⟨0,0,0⟩ (39/4)) (.leaf ⟨1/2,0,0⟩ 10)⟩

theorem adjugate : gramCheck (design points)
    ⟨25165824, fun i j => 524288 * matrix i j⟩ = true := by decide +kernel
theorem exactPeak : peak study optimum = .accept := by decide +kernel
theorem falsePeak : peak study
    ⟨{ optimum.claim with h := 1/3, value := 39/4 }, ⟨0,0,0⟩,
      .leaf ⟨0,0,0⟩ (39/4)⟩ = .reject := by decide +kernel

#print axioms gram_sound
#print axioms injective
#print axioms least_squares
#print axioms translated
#print axioms fit_translated
#print axioms leverage_identity
#print axioms above_iff
#print axioms fit_sound
#print axioms contrast_sound
#print axioms cast_features
#print axioms peak_sound
#print axioms verifyRows_sound
#print axioms fit_ok
#print axioms false_zero
#print axioms identifiable
#print axioms confounded
#print axioms adjugate
#print axioms exactPeak
#print axioms falsePeak

open Lean in
run_elab do
  for thm in [``verifyRows_sound, ``above_iff, ``leverage_identity, ``translated, ``fit_translated,
              ``fit_ok, ``false_zero, ``identifiable, ``confounded, ``cast_features,
              ``adjugate, ``exactPeak, ``falsePeak] do
    for ax in ← collectAxioms thm do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{thm} depends on unexpected axiom {ax}"
