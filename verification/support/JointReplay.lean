import Joint
import Reader

open Lean.Grind Std
namespace Support.Joint

structure Submission where
  n : Nat
  f : Affine n Rat
  g : Affine n Rat
  witness : Witness n Rat

def read : Read Submission := do
  let n ← StateT.lift (← word).toNat?
  -- Bound vector allocation by the two affine forms and flag already present.
  guard (4 * n + 5 ≤ (← get).length)
  let f := Affine.mk (← rat) (← vec n rat)
  let g := Affine.mk (← rat) (← vec n rat)
  if ← flag then return ⟨n, f, g, .yes (← vec n rat)⟩
  return ⟨n, f, g, .no (← rat) (← rat)⟩

def parse (line : String) : Option Submission := do
  let (s, []) ← read.run (line.splitOn " ") | none
  return s

def accept (line : String) : Bool :=
  match parse line with
  | some s => check s.f s.g s.witness
  | none => false

theorem accept_sound (line : String) (ok : accept line) :
    ∃ s, parse line = some s ∧ check s.f s.g s.witness ∧
      (Feasible s.f s.g ↔ s.witness.answer) ∧
      ∀ (R : Type) [Field R] [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R],
        Feasible (s.f.lift R) (s.g.lift R) ↔ s.witness.answer := by
  unfold accept at ok
  split at ok
  · exact ⟨_, by assumption, ok, sound ok, fun R _ _ _ _ _ _ => lift_sound R ok⟩
  · contradiction

private def f : Affine 2 Rat := ⟨-2, fun i => if i = 0 then 2 else 1⟩
private def g (c : Rat) : Affine 2 Rat := ⟨c, fun i => if i = 0 then -4 else 0⟩

theorem fractional_example : Feasible f (g 3) := by
  have ok : check f (g 3) (.yes (fun i => if i = 0 then 5/8 else 1)) := by decide +kernel
  exact (sound ok).mpr rfl

theorem contact_example : 0 < f.peak ∧ 0 < (g 2).peak ∧
    (weighted f (g 2) 2 1).peak = 0 ∧ ¬ Feasible f (g 2) := by
  refine ⟨?_, ?_, ?_, no_sound (a := 2) (b := 1) ?_⟩ <;> decide +kernel

theorem wrong_claims_rejected :
    check f (g 2) (.yes (fun i => if i = 0 then 1/2 else 1)) = false ∧
    check f (g 2) (.yes (fun i => if i = 0 then 1/4 else 2)) = false ∧
    check f (g 3) (.no 2 1) = false ∧ check f (g 3) (.no 0 0) = false := by
  decide +kernel

theorem malformed_rejected (n num den : String) (rest : List String)
    {d : Int} (hd : den.toInt? = some d) (bad : d ≤ 0) :
    read.run (n :: num :: den :: rest) = none := by
  have fail : ¬0 < d := by omega
  have head (t : String) (ts : List String) : word.run (t :: ts) = some (t, ts) := rfl
  have stop (ts : List String) : (failure : Read Unit).run ts = none := rfl
  cases hn : n.toNat? with
  | none => simp [read, head, hn]
  | some k =>
    by_cases len : 4 * k + 5 ≤ rest.length + 1 + 1
    · cases hm : num.toInt? <;>
        simp [read, rat, positive, int, head, hn, hm, hd, guard, fail, len, stop]
    · simp [read, head, hn, guard, len, stop]

#guard accept "0 1 1 2 1 1"
#guard accept "0 0 1 2 1 0 1 1 0 1"
#guard !accept "0 2 1 1 1 0 -1 1 1 1"
#guard !accept "0 1 0 2 1 1"
#guard !accept "0 1 1 2 1 1 0"
#guard !accept "0 1 1 2 1 2"
#guard !accept "0 0 1 2 1 0 1 1"
#guard accept "2 -2 1 2 1 1 1 3 1 -4 1 0 1 1 5 8 1 1"
#guard accept "2 -2 1 2 1 1 1 2 1 -4 1 0 1 0 2 1 1 1"
#guard !accept "2 -2 1 2 1 1 1 3 1 -4 1 0 1 0 2 1 1 1"

end Support.Joint
