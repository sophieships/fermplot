import Factorial

/-! Acceptance and refusal of three-factor layouts by `factorialBasis`.

`example` is checked by the Lean kernel. `#guard` runs the interpreter over whole families of
layouts, and compares with `reference`, which follows `effects_design_shape` step by step. -/

open Spike Spike.Linear Spike.Linear.Factorial
namespace FactorialTests

/-- Sign patterns of the eight corners. -/
def signs : List (Point Rat) :=
  [⟨-1,-1,-1⟩, ⟨1,-1,-1⟩, ⟨-1,1,-1⟩, ⟨1,1,-1⟩, ⟨-1,-1,1⟩, ⟨1,-1,1⟩, ⟨-1,1,1⟩, ⟨1,1,1⟩]

def stars : List (Point Rat) :=
  [⟨-1,0,0⟩, ⟨1,0,0⟩, ⟨0,-1,0⟩, ⟨0,1,0⟩, ⟨0,0,-1⟩, ⟨0,0,1⟩]

def place (c h s : Point Rat) : Point Rat := ⟨c.a + h.a*s.a, c.b + h.b*s.b, c.c + h.c*s.c⟩

/-- Corners at `c ± i`, axial settings at `c ± o`, then the center. -/
def composite (c i o : Point Rat) (corners : List (Point Rat)) : List (Point Rat) :=
  corners.map (place c i) ++ stars.map (place c o) ++ [c]

/-! ### Accepted -/

/-- Temperature and pH at five levels, feed at three, in natural units. -/
def mixed : List (Point Rat) :=
  [⟨34,32/5,1⟩, ⟨40,32/5,1⟩, ⟨34,38/5,1⟩, ⟨40,38/5,1⟩,
   ⟨34,32/5,3⟩, ⟨40,32/5,3⟩, ⟨34,38/5,3⟩, ⟨40,38/5,3⟩,
   ⟨32,7,2⟩, ⟨42,7,2⟩, ⟨37,6,2⟩, ⟨37,8,2⟩, ⟨37,7,1⟩, ⟨37,7,3⟩, ⟨37,7,2⟩]

def mixedBasis : Box := ⟨⟨37,3⟩, ⟨7,3/5⟩, ⟨2,1⟩⟩

example : factorialBasis mixed = some mixedBasis := by decide +kernel
-- The center run is optional; its levels still occur in the axial runs.
example : factorialBasis (mixed.take 14) = some mixedBasis := by decide +kernel
-- Replicates and run order do not matter.
example : factorialBasis (mixed.reverse ++ mixed.take 9 ++ [⟨37,7,2⟩, ⟨37,7,2⟩]) = some mixedBasis := by
  decide +kernel

/-- Five levels on every factor, away from zero and with negative settings. -/
def rotatable (corners : List (Point Rat)) : List (Point Rat) :=
  composite ⟨-5,1/3,100⟩ ⟨1,1/6,10⟩ ⟨5/3,1/4,17⟩ corners

def rotatableBasis : Box := ⟨⟨-5,1⟩, ⟨1/3,1/6⟩, ⟨100,10⟩⟩

example : factorialBasis (rotatable signs) = some rotatableBasis := by decide +kernel
-- Half fraction, then two opposite corners.
example : factorialBasis (rotatable [⟨1,-1,-1⟩, ⟨-1,1,-1⟩, ⟨-1,-1,1⟩, ⟨1,1,1⟩]) = some rotatableBasis := by
  decide +kernel
example : factorialBasis (rotatable [⟨-1,1,-1⟩, ⟨1,-1,1⟩]) = some rotatableBasis := by decide +kernel

/-- Face-centered: three levels on every factor. -/
def faced (corners : List (Point Rat)) : List (Point Rat) :=
  composite ⟨0,0,0⟩ ⟨1,2,3⟩ ⟨1,2,3⟩ corners

example : factorialBasis (faced signs) = some ⟨⟨0,1⟩, ⟨0,2⟩, ⟨0,3⟩⟩ := by decide +kernel
-- One corner is enough here, because the axial runs supply every level.
example : factorialBasis (faced [⟨1,-1,1⟩]) = some ⟨⟨0,1⟩, ⟨0,2⟩, ⟨0,3⟩⟩ := by decide +kernel

/-! ### Refused -/

example : factorialBasis [] = none := by decide +kernel
-- Two-level factorial, without and with a center run.
example : factorialBasis signs = none := by decide +kernel
example : factorialBasis (⟨0,0,0⟩ :: signs) = none := by decide +kernel
-- No corner.
example : factorialBasis (faced []) = none := by decide +kernel
example : factorialBasis (rotatable []) = none := by decide +kernel
-- One axial run missing.
example : factorialBasis (mixed.erase ⟨32,7,2⟩) = none := by decide +kernel
example : factorialBasis (mixed.erase ⟨37,7,3⟩) = none := by decide +kernel
-- All corners on one side leave the first factor with four levels.
example : factorialBasis (rotatable [⟨1,-1,-1⟩, ⟨1,1,-1⟩, ⟨1,-1,1⟩, ⟨1,1,1⟩]) = none := by decide +kernel
-- An edge run, a corner at the outer levels, and a shifted axial run.
example : factorialBasis (⟨40,38/5,2⟩ :: mixed) = none := by decide +kernel
example : factorialBasis (⟨42,8,3⟩ :: mixed) = none := by decide +kernel
example : factorialBasis (⟨42,38/5,2⟩ :: mixed) = none := by decide +kernel
-- An axial run at an inner level.
example : factorialBasis (⟨40,7,2⟩ :: mixed) = none := by decide +kernel
-- A second axial distance gives seven levels.
example : factorialBasis (⟨31,7,2⟩ :: ⟨43,7,2⟩ :: mixed) = none := by decide +kernel

/-- Box-Behnken: every pair of factors crossed with the third at its center. -/
def behnken : List (Point Rat) :=
  [⟨-1,-1,0⟩, ⟨1,-1,0⟩, ⟨-1,1,0⟩, ⟨1,1,0⟩, ⟨-1,0,-1⟩, ⟨1,0,-1⟩, ⟨-1,0,1⟩, ⟨1,0,1⟩,
   ⟨0,-1,-1⟩, ⟨0,1,-1⟩, ⟨0,-1,1⟩, ⟨0,1,1⟩, ⟨0,0,0⟩]

example : factorialBasis behnken = none := by decide +kernel
example : ∀ s, ¬Composite behnken s := factorialBasis_none.mp (by decide +kernel)

/-- `mixed` with its highest and its upper factorial temperature replaced. -/
def shifted (outer inner : Rat) : List (Point Rat) := mixed.map fun p =>
  { p with a := if p.a = 42 then outer else if p.a = 40 then inner else p.a }

example : factorialBasis (shifted 42 40) = some mixedBasis := by decide +kernel
-- `effects_design_shape` allows an asymmetry of 1e-9 in coded units; this decoder allows none.
example : factorialBasis (shifted (42 + 1/1000000000000) 40) = none := by decide +kernel
example : factorialBasis (shifted 42 (40 - 1/1000000000000)) = none := by decide +kernel
-- Each pair symmetric about its own midpoint, but not about the center.
example : factorialBasis (shifted 43 39) = none := by decide +kernel

/-! ### Families, against a transcription of `effects_design_shape` -/

/-- Integer positions of the sorted levels, `-(size/2)` to `size/2`, as `design.py` numbers them. -/
def reference (points : List (Point Rat)) : Option Box := do
  let sorted := fun (f : Point Rat → Rat) =>
    ((points.map f).eraseDups.mergeSort fun x y => decide (x ≤ y)).toArray
  let axes := #[sorted Point.a, sorted Point.b, sorted Point.c]
  guard (axes.all fun v => v.size = 3 ∨ v.size = 5)
  guard (axes.all fun v => (v.zip v.reverse).all fun (x, y) => x + y = v[0]! + v.back!)
  let position := fun (v : Array Rat) (x : Rat) => (v.idxOf x : Int) - (v.size / 2 : Nat)
  let rows := (points.map fun p =>
    [position axes[0]! p.a, position axes[1]! p.b, position axes[2]! p.c]).filter (· ≠ [0,0,0])
  let axial := (List.range 3).flatMap fun i => [-1, 1].map fun (sign : Int) =>
    [0,0,0].set i (sign * (axes[i]!.size / 2 : Nat))
  let corners := rows.filter (!axial.contains ·)
  guard (axial.all rows.contains ∧ corners ≠ [] ∧ corners.all (·.all fun v => v.natAbs = 1))
  let basis := fun (v : Array Rat) =>
    let low := v[v.size/2 - 1]!
    let high := v[v.size/2 + 1]!
    (⟨low + (high - low)/2, (high - low)/2⟩ : Interval)
  return ⟨basis axes[0]!, basis axes[1]!, basis axes[2]!⟩

def subsets : List α → List (List α)
  | [] => [[]]
  | x :: xs => subsets xs ++ (subsets xs).map (x :: ·)

/-- Layouts from each of the 256 sets of corners at unit distance, with the outer levels `o`. -/
def family (o : Point Rat) : List (List (Point Rat)) :=
  (subsets signs).map (composite ⟨0,0,0⟩ ⟨1,1,1⟩ o)

def accepted (designs : List (List (Point Rat))) : Nat :=
  designs.countP fun d => factorialBasis d = some ⟨⟨0,1⟩, ⟨0,1⟩, ⟨0,1⟩⟩

def refused (designs : List (List (Point Rat))) : Nat := designs.countP (factorialBasis · = none)

def agrees (designs : List (List (Point Rat))) : Bool :=
  designs.all fun d => factorialBasis d = reference d

-- A factor with five levels needs corners on both of its sides. Inclusion and exclusion over
-- the sides gives the counts: 255, 256-2*16+1, 256-4*16+4*4-1 and 256-6*16+12*4-8*2+1.
#guard (family ⟨1,1,1⟩).length = 256
#guard accepted (family ⟨1,1,1⟩) = 255 ∧ refused (family ⟨1,1,1⟩) = 1
#guard accepted (family ⟨2,1,1⟩) = 225 ∧ refused (family ⟨2,1,1⟩) = 31
#guard accepted (family ⟨2,1,3⟩) = 207 ∧ refused (family ⟨2,1,3⟩) = 49
#guard accepted (family ⟨2,3/2,3⟩) = 193 ∧ refused (family ⟨2,3/2,3⟩) = 63
#guard [⟨1,1,1⟩, ⟨2,1,1⟩, ⟨2,1,3⟩, ⟨2,3/2,3⟩].all fun o => agrees (family o)

/-- `base` with one more run at each setting of the five-level grid. -/
def added : List (List (Point Rat)) :=
  let base := composite ⟨0,0,0⟩ ⟨1,1,1⟩ ⟨2,2,2⟩ signs
  let levels : List Rat := [-2,-1,0,1,2]
  levels.flatMap fun a => levels.flatMap fun b => levels.map fun c => ⟨a,b,c⟩ :: base

-- Only the 15 settings already in the design can be added.
#guard added.length = 125 ∧ accepted added = 15 ∧ refused added = 110
#guard agrees added

/-- Every subset of the axial and center runs of a mixed design, with all corners. -/
def thinned : List (List (Point Rat)) :=
  (subsets (⟨0,0,0⟩ :: stars)).map fun s => signs ++ s.map (place ⟨0,0,0⟩ ⟨2,1,1⟩)

-- All six axial runs are needed; the center is free.
#guard thinned.length = 128 ∧ accepted thinned = 2 ∧ refused thinned = 126
#guard agrees thinned
#guard agrees [[], signs, behnken, mixed, shifted 43 39, faced signs, rotatable signs]

/-! ### Use of the proofs -/

example : ∃ p ∈ mixed, p.a = 37 - 3 := by
  obtain ⟨_, h, _, _⟩ := factorialBasis_levels (show factorialBasis mixed = some mixedBasis by decide +kernel)
  exact h.2.2.1

/-- info: 'Spike.Linear.factorialBasis_iff' depends on axioms: [propext, Classical.choice, Quot.sound] -/
#guard_msgs in #print axioms factorialBasis_iff
/-- info: 'Spike.Linear.factorialBasis_pos' depends on axioms: [propext, Classical.choice, Quot.sound] -/
#guard_msgs in #print axioms factorialBasis_pos
/-- info: 'Spike.Linear.factorialBasis_congr' depends on axioms: [propext, Classical.choice, Quot.sound] -/
#guard_msgs in #print axioms factorialBasis_congr
/-- info: 'Spike.Linear.factorialBasis_levels' depends on axioms: [propext, Classical.choice, Quot.sound] -/
#guard_msgs in #print axioms factorialBasis_levels
/-- info: 'Spike.Linear.factorialBasis_coded' depends on axioms: [propext, Classical.choice, Quot.sound] -/
#guard_msgs in #print axioms factorialBasis_coded

end FactorialTests
