import BoxVerify

open Std Lean.Grind
namespace Spike.Linear

variable {n : Nat}

def gapCheck (s : Study n) (m : Model) (k : Rat) : Bool :=
  decide (Proper s.box ∧ 0 ≤ k) && checked s m && spans s && gapBound m.inv.matrix m.H s.box k

def gapProof : Read (Model × Rat) := do
  let m ← readModel
  guard ((← word) = "gap")
  return (m, ← rat)

def verifyGap (raw cert : String) : Bool :=
  match submitted gapProof raw cert with
  | some (r, m, k) => gapCheck r.study m k
  | none => false

variable {R : Type} [CommRing R] [LE R] [LT R] (e : Embedding R)
  [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

def GapResult (s : Study n) (m : Model) (k : Rat) : Prop :=
  Proper s.box ∧ 0 ≤ k ∧ FitBox e s m ∧ ∀ x, Inside e.cast s.box x →
    InRanges e s x ∧ Supported e m x ∧
    e.cast k * normSq x ≤ e.cast m.H - leverage (liftM e.cast m.inv.matrix) (features x)

theorem gap_sound (s : Study n) (m : Model) (k : Rat) (ok : gapCheck s m k) : GapResult e s m k := by
  simp only [gapCheck, Bool.and_eq_true, decide_eq_true_eq] at ok
  obtain ⟨⟨⟨⟨box, low⟩, fit⟩, ranges⟩, bound⟩ := ok
  refine ⟨box, low, checked_sound e s m fit, fun x hx => ?_⟩
  have gap := gapBound_sound e _ _ _ _ bound x hx
  have h := le_trans (gap_nonneg e x _ low) gap
  refine ⟨spans_sound e s ranges x hx, ?_, gap⟩
  unfold Supported
  grind

theorem verifyGap_sound (raw cert : String) (ok : verifyGap raw cert) :
    ∃ r m k tail, tokens cert = tokens raw ++ tail ∧ parse boxRequest (tokens raw) = some r ∧
      parse gapProof tail = some (m, k) ∧ GapResult e r.study m k := by
  simp only [verifyGap] at ok
  split at ok
  · rename_i r m k h
    obtain ⟨tail, echo, hr, hc⟩ := submitted_echo h
    exact ⟨r, m, k, tail, echo, hr, hc, gap_sound e _ _ _ ok⟩
  · contradiction

end Spike.Linear
