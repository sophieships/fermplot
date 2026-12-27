import Lean
import Check

#print axioms Support.Closure.conservation
#print axioms Support.Closure.accept_sound
#print axioms Support.Closure.threshold_publishes
#print axioms Support.Closure.wrong_decision_rejected

#print axioms Support.inverse_correct
#print axioms Support.coordinate_sound
#print axioms Support.Deletion.Inverse.loss_iff
#print axioms Support.Deletion.Inverse.saturated
#print axioms Support.Deletion.Inverse.duplicate
#print axioms Support.Deletion.Inverse.others_eq
#print axioms Support.Deletion.Inverse.off_diagonal
#print axioms Support.Deletion.Inverse.fast
#print axioms Support.Deletion.Inverse.update_inverse
#print axioms Support.Deletion.Inverse.trace_bound
#print axioms Support.Deletion.Inverse.clear
#print axioms Support.Deletion.factor_terms
#print axioms Support.Deletion.cutoff_le
#print axioms Support.Deletion.planner_clear
#print axioms Support.Deletion.accept_sound
#print axioms Support.Deletion.Record.deletion_example
#print axioms Support.Deletion.Record.wrong_maximum_rejected

#print axioms Support.Joint.sound
#print axioms Support.Joint.no_complete
#print axioms Support.Joint.complete
#print axioms Support.Joint.lift_sound
#print axioms Support.Joint.lift_iff
#print axioms Support.Joint.accept_sound
#print axioms Support.Joint.fractional_example
#print axioms Support.Joint.contact_example
#print axioms Support.Joint.wrong_claims_rejected
#print axioms Support.Joint.malformed_rejected

open Lean in
run_cmd do
  let env ← getEnv
  let allowed := [``propext, ``Classical.choice, ``Quot.sound]
  let mut declarations := 0
  let mut theorems := 0
  for entry in ← (System.FilePath.mk ".").readDir do
    if entry.path.extension == some "lean" && entry.fileName != "Audit.lean" then
      let mod := entry.path.fileStem.get!.toName
      let some idx := env.getModuleIdx? mod | throwError "unloaded verification module {mod}"
      for info in env.header.moduleData[idx.toNat]!.constants do
        declarations := declarations + 1
        if info matches .thmInfo _ then theorems := theorems + 1
        for ax in ← collectAxioms info.name do
          unless allowed.contains ax do
            throwError "{info.name} depends on unapproved axiom {ax}"
  logInfo m!"Audited {declarations} declarations, including {theorems} theorems"
