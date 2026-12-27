import Reader

namespace Support.Closure

structure Row where
  start : Rat
  stop : Rat
  delivered : Rat
  withdrawn : Rat
  removed : Rat
  net : Rat

def Row.input (r : Row) := r.start + r.delivered
def Row.output (r : Row) := r.stop + r.withdrawn + r.removed

def formed (xs : List Rat) := (xs.map fun x => max x 0).sum
def consumed (xs : List Rat) := (xs.map fun x => max (-x) 0).sum

theorem conservation (rows : List Row) (oxygen : Rat)
    (valid : ∀ r ∈ rows, r.net = r.output - r.input) :
    consumed (oxygen :: rows.map Row.net) - formed (oxygen :: rows.map Row.net) =
      (rows.map Row.input).sum - ((rows.map Row.output).sum + oxygen) := by
  induction rows with
  | nil => simp [consumed, formed, Rat.max_def]; split <;> split <;> grind
  | cons r rs ih =>
    have net := valid r (by simp)
    specialize ih (fun x hx => valid x (by simp [hx]))
    simp only [consumed, formed, List.map_cons, List.sum_cons] at *
    have splitNet : max (-r.net) 0 - max r.net 0 = -r.net := by
      simp only [Rat.max_def]
      split <;> split <;> grind
    grind

def rounded (x : Rat) : Int := (x * 1000000000 + 1/2).floor

structure Record where
  electrons : Bool
  uptake : Rat
  oxygen : Rat
  rows : List Row
  made : Rat
  used : Rat
  deficit : Rat
  reportedDeficit : Rat
  ratio : Option Rat

namespace Record

variable (r : Record)

def incoming := (r.rows.map Row.input).sum
def nets := r.oxygen :: r.rows.map Row.net

def check : Bool := decide (
  (r.electrons = true ∨ r.uptake = 0) ∧ r.oxygen = 4 * r.uptake ∧
  (∀ row ∈ r.rows, row.net = row.output - row.input) ∧
  0 < r.incoming ∧ r.made = formed r.nets ∧ r.used = consumed r.nets ∧
  r.deficit = r.used - r.made ∧ rounded r.reportedDeficit = rounded r.deficit ∧
  r.ratio.map rounded =
    if 0 < r.used ∧ r.incoming ≤ 20 * r.used then some (rounded (r.made / r.used)) else none)

def Correct : Prop :=
  r.oxygen = (if r.electrons then 4 * r.uptake else 0) ∧
  (∀ row ∈ r.rows, row.net = row.output - row.input) ∧
  0 < r.incoming ∧ r.made = formed r.nets ∧ r.used = consumed r.nets ∧
  r.deficit = r.used - r.made ∧
  r.deficit = r.incoming - ((r.rows.map Row.output).sum + r.oxygen) ∧
  rounded r.reportedDeficit = rounded r.deficit ∧
  (r.ratio.isSome ↔ 0 < r.used ∧ r.incoming / 20 ≤ r.used) ∧
  ∀ q, r.ratio = some q → rounded q = rounded (r.made / r.used)

theorem sound (ok : r.check) : r.Correct := by
  obtain ⟨gas, oxygen, rows, pos, made, used, deficit, reported, ratio⟩ :=
    of_decide_eq_true ok
  refine ⟨?_, rows, pos, made, used, deficit, ?_, reported, ?_, ?_⟩
  · split <;> grind
  · rw [deficit, made, used]
    exact conservation r.rows r.oxygen rows
  · cases h : r.ratio <;> rw [h] at ratio <;> split at ratio <;> simp_all <;> grind
  · intro q h
    rw [h] at ratio
    split at ratio <;> simp_all

end Record

def read : Read Record := do
  let electrons ← flag
  let uptake ← rat
  let oxygen ← rat
  let n ← count
  let rows ← (List.range n).mapM fun _ => do
    return Row.mk (← rat) (← rat) (← rat) (← rat) (← rat) (← rat)
  let made ← rat
  let used ← rat
  let deficit ← rat
  let reported ← rat
  let ratio ← if ← flag then some <$> rat else pure none
  return ⟨electrons, uptake, oxygen, rows, made, used, deficit, reported, ratio⟩

def parse (line : String) : Option Record := do
  let (r, []) ← read.run (line.splitOn " ") | none
  return r

def accept (line : String) : Bool :=
  match parse line with
  | some r => r.check
  | none => false

theorem accept_sound (line : String) (ok : accept line) :
    ∃ r, parse line = some r ∧ r.Correct := by
  unfold accept at ok
  split at ok
  · exact ⟨_, by assumption, Record.sound _ ok⟩
  · contradiction

private def threshold : Record :=
  ⟨false, 0, 0, [⟨20, 19, 0, 0, 0, -1⟩], 0, 1, 1, 1, some 0⟩

theorem threshold_publishes : threshold.check = true := by decide +kernel

theorem wrong_decision_rejected :
    { threshold with ratio := none }.check = false := by decide +kernel

end Support.Closure
