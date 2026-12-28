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

/-- Round to the nearest binary64 spacing, with ties to even, for finite results. -/
def binary64 (x : Rat) : Rat :=
  if x = 0 then 0 else
  let e := (x.num.natAbs.log2 : Int) - (x.den.log2 : Int)
  let exponent := if x.abs < (2 : Rat) ^ e then e - 1 else e
  let step := (2 : Rat) ^ (max exponent (-1022) - 52)
  let scaled := x / step
  let n := scaled.floor
  let delta := scaled - n
  let rounded := if delta < 1/2 ∨ (delta = 1/2 ∧ n % 2 = 0) then n else n + 1
  rounded * step

inductive Outcome where
  | agreed
  | boundary_rounding_ambiguous
  | mismatch
  deriving DecidableEq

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
  ambiguous : Bool

namespace Record

variable (r : Record)

def incoming := (r.rows.map Row.input).sum
def nets := r.oxygen :: r.rows.map Row.net

def roundedMade := binary64 (formed (r.nets.map binary64))
def roundedUsed := binary64 (consumed (r.nets.map binary64))

def report : Option Rat :=
  if 0 < r.roundedUsed ∧ binary64 (binary64 (1/20) * binary64 r.incoming) ≤ r.roundedUsed
  then some (binary64 (r.roundedMade / r.roundedUsed))
  else none

def classification : Outcome :=
  if r.ratio.isSome = decide (r.incoming ≤ 20 * r.used) then .agreed
  else .boundary_rounding_ambiguous

def claim : Outcome := if r.ambiguous then .boundary_rounding_ambiguous else .agreed

def outcome : Outcome :=
  if (r.electrons = true ∨ r.uptake = 0) ∧ r.oxygen = 4 * r.uptake ∧
    (∀ row ∈ r.rows, row.net = row.output - row.input) ∧
    0 < r.incoming ∧ r.made = formed r.nets ∧ r.used = consumed r.nets ∧
    r.deficit = r.used - r.made ∧
    (r.reportedDeficit - r.deficit).abs * 2^50 ≤ r.made + r.used ∧
    r.reportedDeficit = binary64 (r.roundedUsed - r.roundedMade) ∧ r.ratio = r.report
  then r.classification else .mismatch

def check : Bool := decide (r.outcome = r.claim)

def Correct : Prop :=
  r.oxygen = (if r.electrons then 4 * r.uptake else 0) ∧
  (∀ row ∈ r.rows, row.net = row.output - row.input) ∧
  0 < r.incoming ∧ r.made = formed r.nets ∧ r.used = consumed r.nets ∧
  r.deficit = r.used - r.made ∧
  r.deficit = r.incoming - ((r.rows.map Row.output).sum + r.oxygen) ∧
  (r.reportedDeficit - r.deficit).abs * 2^50 ≤ r.made + r.used ∧
  r.reportedDeficit = binary64 (r.roundedUsed - r.roundedMade) ∧ r.ratio = r.report ∧
  (r.ambiguous = false ↔ (r.ratio.isSome ↔ r.incoming / 20 ≤ r.used))

theorem sound (ok : r.check) : r.Correct := by
  have h : r.outcome = r.claim := of_decide_eq_true ok
  unfold outcome claim at h
  split at h
  · rename_i valid
    obtain ⟨gas, oxygen, rows, pos, made, used, deficit, bound, reported, ratio⟩ := valid
    refine ⟨?_, rows, pos, made, used, deficit, ?_, bound, reported, ratio, ?_⟩
    · split <;> grind
    · rw [deficit, made, used]
      exact conservation r.rows r.oxygen rows
    · unfold classification at h
      split at h <;> split at h <;> grind
  · split at h <;> contradiction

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
  return ⟨electrons, uptake, oxygen, rows, made, used, deficit, reported, ratio, ← flag⟩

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
  ⟨false, 0, 0, [⟨20, 19, 0, 0, 0, -1⟩], 0, 1, 1, 1, some 0, false⟩

theorem threshold_publishes : threshold.check = true := by decide +kernel

theorem wrong_decision_rejected :
    { threshold with ratio := none }.check = false := by decide +kernel

end Support.Closure
