import Lean
import Verdict

open Spike.Linear Spike.Linear.Live
#print axioms nearest64_sound
#print axioms reportedMean_sound
#print axioms display_bound
#print axioms training_bound
#print axioms policy_sound
#print axioms agreement_sound
#print axioms aggregate_sound
#print axioms aggregate_isSome
#print axioms claim_rows
#print axioms leverage_one_iff_without
#print axioms FitBox.leverage_one
#print axioms verdict_sound

open Lean in
run_elab do
  for decl in [``nearest64_sound, ``reportedMean_sound, ``display_bound, ``training_bound, ``policy_sound, ``agreement_sound,
      ``aggregate_sound, ``aggregate_isSome, ``claim_rows, ``leverage_one_iff_without,
      ``FitBox.leverage_one, ``verdict_sound] do
    for ax in ← collectAxioms decl do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "Unexpected dependency {ax}"
