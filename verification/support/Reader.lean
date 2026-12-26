import Linear

namespace Support

abbrev Read := StateT (List String) Option

def word : Read String
  | s :: rest => some (s, rest)
  | [] => none

def int : Read Int := do StateT.lift (← word).toInt?

def positive : Read Int := do
  let n ← int
  guard (0 < n)
  return n

def flag : Read Bool := do
  match ← word with
  | "1" => return true
  | "0" => return false
  | _ => failure

def rat : Read Rat := do
  let num ← int
  let den ← positive
  return (num : Rat) / (den : Rat)

def vec (n : Nat) (read : Read α) : Read (Vec n α) := do
  let xs := (← (List.range n).mapM (fun _ => read)).toArray
  if h : xs.size = n then return fun i => xs[i.val]'(h.symm ▸ i.isLt)
  else failure

end Support
