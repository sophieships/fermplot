import Lean
import BoxMain
import BoxTranslation

open Spike Spike.Linear

private def cube : Box := ⟨⟨-1,1⟩,⟨-1,1⟩,⟨-1,1⟩⟩

private def flat : Model :=
  ⟨⟨1,fun _ _ => 0⟩, fun _ => 0, 1, 0⟩

private def threshold1 : Threshold := ⟨.upper,1,⟨1,1⟩⟩

theorem equality_counterexample :
    inspectBox cube flat threshold1 (.point ⟨1,1,1⟩) = .uncleared ⟨1,1,1⟩ := by decide +kernel

theorem bad_split :
    inspectBox cube flat threshold1 (.cover (.split .b 1 .leaf .leaf)) = .reject := by decide +kernel

theorem unsampled_dip :
    bounded cube true (fun p => (p.a - 1/4)*(p.a - 1/4) - 1/64) = false := by decide +kernel

theorem positive_leaf :
    bounded cube true (fun p => 2 + p.a*p.b*p.c*p.a) = true := by decide +kernel

#print axioms coeff_sound
#print axioms field_degree
#print axioms bounded_sound
#print axioms checked_sound
#print axioms spans_sound
#print axioms spans_needed
#print axioms sosCheck_sound
#print axioms sosField_sound
#print axioms tests_sound
#print axioms covers_sound
#print axioms box_sound
#print axioms box_translated
#print axioms verifyBox_sound
#print axioms equality_counterexample
#print axioms bad_split
#print axioms unsampled_dip
#print axioms positive_leaf

open Lean in
run_elab do
  for thm in [``verifyBox_sound, ``box_translated, ``sosCheck_sound, ``sosField_sound, ``equality_counterexample, ``bad_split,
              ``unsampled_dip, ``positive_leaf] do
    for ax in ← collectAxioms thm do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{thm} depends on unexpected axiom {ax}"
