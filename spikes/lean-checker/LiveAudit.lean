import Lean
import Verdict
import MeanRound

open Spike.Linear Spike.Linear.Live
#print axioms nearest64_sound
#print axioms nearest64_iff
#print axioms nearest64_exists
#print axioms nearest64_unique
#print axioms reportedMean_iff_rounds
#print axioms reportedMean_exists
#print axioms reportedMean_unique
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
  for decl in [``nearest64_sound, ``nearest64_iff, ``nearest64_exists, ``nearest64_unique,
      ``reportedMean_iff_rounds, ``reportedMean_exists, ``reportedMean_unique, ``reportedMean_sound, ``display_bound, ``training_bound, ``policy_sound, ``agreement_sound,
      ``aggregate_sound, ``aggregate_isSome, ``claim_rows, ``leverage_one_iff_without,
      ``FitBox.leverage_one, ``verdict_sound] do
    for ax in ← collectAxioms decl do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "Unexpected dependency {ax}"
