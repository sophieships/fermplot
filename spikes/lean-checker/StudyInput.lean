import Surface
import Input

namespace Spike.Linear

abbrev Read := StateT (List String) Option

def word : Read String
  | s :: rest => some (s, rest)
  | [] => none

def rat : Read Rat := do StateT.lift (number (← word))

def count : Read Nat := do
  let n ← StateT.lift (← word).toNat?
  guard (0 < n ∧ n ≤ (← get).length)
  return n

def vec (n : Nat) (read : Read α) : Read (Vec n α) := do
  let xs := (← (List.range n).mapM (fun _ => read)).toArray
  if h : xs.size = n then return fun i => xs[i.val]'(h.symm ▸ i.isLt)
  else failure

def interval : Read Interval := do return ⟨← rat, ← rat⟩
def point : Read (Point Rat) := do return ⟨← rat, ← rat, ← rat⟩

def threshold : Read (Option Threshold) := do
  match ← word with
  | "none" => return none
  | "upper" => return some ⟨.upper, ← rat, ← interval⟩
  | "lower" => return some ⟨.lower, ← rat, ← interval⟩
  | _ => failure

def readStudy (revision response : String) (n : Nat) : Read (Study n) := do
  guard ((← word) = "A")
  let a ← word
  guard ((← word) = "B")
  let b ← word
  guard ((← word) = "C")
  let c ← word
  let box : Box := ⟨← interval, ← interval, ← interval⟩
  let l ← threshold
  let rows ← vec n (do return (← point, ← rat))
  return ⟨revision, ⟨a,b,c⟩, response, box, l, fun i => (rows i).1, fun i => (rows i).2⟩

def readInverse (p : Nat) : Read (Inverse p) := do
  let integer : Read Int := do StateT.lift (← word).toInt?
  return ⟨← integer, ← vec p (vec p integer)⟩

def parse (read : Read α) (ts : List String) : Option α := do
  let (x, []) ← read.run ts | none
  return x

end Spike.Linear
