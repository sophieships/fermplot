import Lean
import Natural

open Spike Spike.Linear.Live

private def run (id : String) (x y : Rat) : Run := ⟨id, id, none, ⟨x,y,x+y⟩, x⟩

/-- Runs at 20 to 40, 5 to 7 and 25 to 47, with a setting inside them. -/
private def sample : Source :=
  ⟨"r", "y", "1", .upper, 100,
    ⟨⟨"A","1",28,2⟩, ⟨"B","1",6,1/2⟩, ⟨"C","1",36,0⟩⟩,
    (List.range 11).map fun (i : Nat) => run (toString i) (20 + 2*(i : Rat)) (5 + (i : Rat)/5)⟩

#guard sample.window = ⟨⟨26,30⟩, ⟨11/2,13/2⟩, ⟨36,36⟩⟩
#guard (derive sample).map (·.coding) = some ⟨⟨30,10⟩, ⟨6,1⟩, ⟨36,11⟩⟩
#guard (derive sample).map (·.study.box) = some ⟨⟨-2/5,0⟩, ⟨-1/2,1/2⟩, ⟨0,0⟩⟩
#guard (derive sample).map (fun d => codeBox d.coding sample.window) =
  (derive sample).map (·.study.box)

-- A factor that never varies has no positive half-range, so no study is derived.
#guard (derive {sample with rows := sample.rows.map fun r => {r with levels.a := 20}}).isNone

-- Positivity is needed: a negative half-range turns the box inside out.
#guard codeBox ⟨⟨30,-10⟩, ⟨6,1⟩, ⟨36,11⟩⟩ sample.window = ⟨⟨2/5,0⟩, ⟨-1/2,1/2⟩, ⟨0,0⟩⟩

open Lean in
run_elab do
  for decl in [``toCoded_le, ``inside_iff, ``coordinates_natural, ``natural_coordinates,
      ``coordinates_cast, ``derive_coded, ``Coded.physical, ``Agreement.physical,
      ``claim_physical, ``verdict_physical] do
    for ax in ← collectAxioms decl do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "Unexpected dependency {ax}"
