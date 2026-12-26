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

def count : Read Nat := do
  let n ← StateT.lift (← word).toNat?
  guard (0 < n ∧ n ≤ (← get).length)
  return n

def vec (n : Nat) (read : Read α) : Read (Vec n α) := do
  let xs := (← (List.range n).mapM (fun _ => read)).toArray
  if h : xs.size = n then return fun i => xs[i.val]'(h.symm ▸ i.isLt)
  else failure

/-- Compare the integer encoding with the original float's independent numerator and denominator. -/
def coordinate (scale : Int) : Read Int := do
  let value ← int
  let num ← int
  let den ← positive
  guard (value * den = num * scale)
  return value

private theorem read_int {α : Type} {k : Int → Read α} {raw : List String} {result : α × List String}
    (ok : (int >>= k).run raw = some result) :
    ∃ token n rest, raw = token :: rest ∧ token.toInt? = some n ∧ (k n).run rest = some result := by
  cases raw with
  | nil => contradiction
  | cons s ss =>
    cases h : s.toInt? with
    | none =>
      simp [int, word, StateT.run, StateT.lift, Bind.bind, StateT.bind, h] at ok
    | some x =>
      refine ⟨s, x, ss, rfl, h, ?_⟩
      simpa [int, word, StateT.run, StateT.lift, Bind.bind, StateT.bind, h] using ok

theorem coordinate_sound {scale value : Int} (pos : 0 < scale) {raw rest : List String}
    (ok : (coordinate scale).run raw = some (value, rest)) :
    ∃ v n d num den, raw = v :: n :: d :: rest ∧ v.toInt? = some value ∧
      n.toInt? = some num ∧ d.toInt? = some den ∧ 0 < den ∧
      (value : Rat) * (scale : Rat)⁻¹ = (num : Rat) / (den : Rat) := by
  unfold coordinate positive at ok
  obtain ⟨v, i, _, rfl, hv, ok⟩ := read_int ok
  obtain ⟨n, num, _, rfl, hn, ok⟩ := read_int ok
  rw [bind_assoc] at ok
  obtain ⟨d, den, _, rfl, hd, ok⟩ := read_int ok
  by_cases h : 0 < den
  · by_cases eq : i * den = num * scale
    · simp [guard, h, eq] at ok
      obtain ⟨rfl, rfl⟩ := ok
      refine ⟨v, n, d, num, den, rfl, hv, hn, hd, h, ?_⟩
      have nz := Rat.ne_of_gt (Rat.intCast_pos.mpr pos)
      have nd := Rat.ne_of_gt (Rat.intCast_pos.mpr h)
      have ratio := congrArg (fun x : Int => (x : Rat)) eq
      simp only [Rat.intCast_mul] at ratio
      grind
    · simp [guard, h, eq] at ok
      obtain ⟨⟨_, failed⟩, _⟩ := ok
      contradiction
  · simp [guard, h] at ok
    contradiction

end Support
