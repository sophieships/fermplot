import Aggregation
import Interpolation

open Std Lean.Grind
namespace Spike.Linear.Live

variable {R : Type} [CommRing R] [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

def Published (name : String) (code : UInt32) (k : Claim) (h : Rat) : Prop :=
  match k with
  | .verified => (name = "verified" ∧ code = 0 ∧ h < 1) ∨
    (name = "verified (training leverage 1)" ∧ code = 5 ∧ h = 1)
  | .grouped => name = "calculation_only grouped" ∧ code = 3
  | .fallback => (name = "fallback" ∧ code = 4 ∧ h < 1) ∨
    (name = "fallback (training leverage 1)" ∧ code = 6 ∧ h = 1)

private theorem published {k : Claim} {h : Rat} (le : h ≤ 1) :
    Published (label k h).1 (label k h).2 k h := by
  cases k <;> by_cases eq : h = 1 <;> simp [Published, label, eq] <;> grind

/-- Every successful exit identifies the checked rows, decision, and any interpolation warning. -/
theorem verdict_sound (e : Embedding R) (raw observed cert name : String) (code : UInt32)
    (result : verdict raw observed cert = (name, code)) (parsed : code ≠ 1) (matched : code ≠ 2) :
    ∃ r k, Agreement e raw observed cert r k ∧ Published name code k r.proof.model.H ∧
      (List.ofFn r.data.batches |>.flatMap Batch.members).Perm
        (r.input.rows.map fun run => (run.id, run.value)) ∧
      (k ≠ .grouped → (List.ofFn r.data.batches).Perm (r.input.rows.map Run.single)) ∧
      (r.proof.model.H = 1 ↔ ∃ i, ∀ y,
        let X := liftM e.cast (design r.data.study.points)
        mv X (beta X (liftM e.cast r.proof.model.inv.matrix) y) i = y i) := by
  unfold verdict at result
  split at result
  · cases result; contradiction
  · rename_i r hr
    dsimp only at result
    split at result
    · rename_i k hk
      have checked := agreement_sound e _ _ _ r k hr hk
      obtain ⟨_,_,groups,_,single⟩ := claim_rows hr hk
      have fit := checked.box.2.1
      have info := published (k := k) fit.leverage_le_one
      rw [result] at info
      exact ⟨r, k, checked, info, groups.members, single, fit.leverage_one_iff⟩
    · cases result; contradiction

end Spike.Linear.Live
