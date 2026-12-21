import Lean
import Live

open Spike.Linear.Live
#print axioms agreement_sound

open Lean in
run_elab do
  for ax in ← collectAxioms ``agreement_sound do
    unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
      throwError "Unexpected dependency {ax}"
