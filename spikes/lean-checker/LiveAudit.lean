import Lean
import Live

open Spike.Linear Spike.Linear.Live
#print axioms nearest64_sound
#print axioms reportedMean_sound
#print axioms display_bound
#print axioms training_bound
#print axioms policy_sound
#print axioms agreement_sound

open Lean in
run_elab do
  for decl in [``nearest64_sound, ``reportedMean_sound, ``display_bound, ``training_bound, ``policy_sound, ``agreement_sound] do
    for ax in ← collectAxioms decl do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "Unexpected dependency {ax}"
