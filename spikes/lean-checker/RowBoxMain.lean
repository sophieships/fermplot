import RowBoxOutside
import StudyInput

open Lean.Grind Std
namespace Spike.Linear

structure RowRequest where
  n : Nat
  p : Nat
  X : Mat n p Rat
  center : Vec p Rat
  radius : Vec p Rat
  slack : Rat
  inverse : Inverse p

def rowRequest : Read RowRequest := do
  guard ((← word) = "row-box-v1")
  let n ← count
  let p ← count
  return ⟨n, p, ← vec n (vec p rat), ← vec p rat, ← vec p rat, ← rat, ← readInverse p⟩

def rowAnswer (r : RowRequest) : String :=
  if 0 < r.n ∧ 0 ≤ r.slack ∧ (∀ j, 0 ≤ r.radius j) ∧ gramCheck r.X r.inverse then
    if rowBoxWithin r.X r.inverse r.center r.radius r.slack then "within"
    else if rowBoxBeyond r.X r.inverse r.center r.radius r.slack then "beyond"
    else "unresolved"
  else "invalid"

def checkRowBox (input : String) : String :=
  match parse rowRequest (tokens input) with
  | some r => rowAnswer r
  | none => "malformed"

variable {R : Type} [CommRing R] [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R]
  [OrderedRing R] [DecidableLE R] (e : Embedding R)

def RowGuarantee (r : RowRequest) (answer : String) : Prop :=
  (∃ B, RightInverse (liftM e.cast r.X) B) ∧
  ∀ B, RightInverse (liftM e.cast r.X) B →
    (answer = "within" → ∀ x, InRowBox e r.center r.radius x →
      leverage B x ≤ (1 + e.cast r.slack) * maxLeverage e r.X B) ∧
    (answer = "beyond" → ∀ x, InRowBox e r.center r.radius x →
      (1 + e.cast r.slack) * maxLeverage e r.X B < leverage B x)

theorem checkRowBox_sound {input : String}
    (ok : checkRowBox input = "within" ∨ checkRowBox input = "beyond") :
    ∃ r, parse rowRequest (tokens input) = some r ∧ RowGuarantee e r (checkRowBox input) := by
  unfold checkRowBox at *
  split at ok
  · rename_i r h
    refine ⟨r, h, ?_⟩
    unfold rowAnswer at *
    split at ok
    · rename_i valid
      rw [ite_eq_left valid]
      split
      · rename_i inside
        obtain ⟨existsInv, all⟩ := rowBoxWithin_sound e _ _ _ _ _ inside
        exact ⟨existsInv, fun B inv => ⟨fun _ => all B inv, by intro h; contradiction⟩⟩
      · rename_i no
        split
        · rename_i outside
          obtain ⟨existsInv, all⟩ := rowBoxBeyond_sound e _ _ _ _ _ outside
          exact ⟨existsInv, fun B inv => ⟨by intro h; contradiction, fun _ => all B inv⟩⟩
        · rename_i nz
          simp [no, nz] at ok
    · simp at ok
  · simp at ok

end Spike.Linear

def main (args : List String) : IO UInt32 := do
  if args.isEmpty then throw (IO.userError "expected row box files")
  let mut code := 0
  for path in args do
    let answer := Spike.Linear.checkRowBox (← IO.FS.readFile path)
    IO.println answer
    if answer = "invalid" ∨ answer = "malformed" then code := 2
  return code
