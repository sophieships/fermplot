import Grid

/-!
Replay of one production grid search against `check`.

A `Search` holds the requested axes, the outcome recorded at each evaluated setting, and the fields
that `search_equipment_grid` published. `replay` rebuilds the grid from the axes, ranks the recorded
outcomes and lists every published field that differs. `replay_sound` states what an empty list
proves about the published fields. The outcomes themselves are hypotheses.
-/

open Std
namespace Spike.Grid

deriving instance DecidableEq for Except

/-- A requested axis: `low`, `low + step`, and so on through `high`. -/
structure Axis where
  low : Rat
  high : Rat
  step : Rat

def Axis.values (a : Axis) : List Rat :=
  (List.range (((a.high - a.low) / a.step).floor.toNat + 1)).map fun (i : Nat) => a.low + a.step * i

/-- An evaluated setting. `box` is `none` where production checked no tolerance box. -/
structure Cell where
  point : Setting
  center : Status
  score : Option Rat
  box : Option Status

/-- An unchecked box is unresolved. A score counts only at a passing center. -/
def Cell.row (c : Cell) : Row where
  point := c.point
  center := match c.center, c.score with
    | .pass, some v => .pass v
    | .fail, _ => .fail
    | _, _ => .unresolved none
  box := c.box.getD .unresolved

inductive GridStatus where
  | optimal | infeasible | unresolved | budgetExhausted
  deriving DecidableEq

structure Search where
  objective : Objective
  axes : List Axis
  cells : List Cell
  total : Nat
  evaluated : Nat
  feasible : Nat
  pointwiseStatus : GridStatus
  pointwise : Option (Setting × Rat)
  robustStatus : GridStatus
  robust : Option (Setting × Rat)
  robustBound : Option Rat

inductive Field where
  | total | evaluated | feasible | pointwiseStatus | pointwise | robustStatus | robust | robustBound
  deriving DecidableEq

def Answer.winner : Answer → Option (Setting × Rat)
  | .best p v | .provisional p v _ _ => some (p, v)
  | _ => none

def Answer.bound : Answer → Option Rat
  | .best _ v => some v
  | .provisional _ _ _ b | .undecided _ b => b
  | .infeasible => none

/-- `check` does not say why a choice is open, so either open status fits an open answer. -/
def Answer.allows : Answer → GridStatus → Bool
  | .best .., s => s = .optimal
  | .infeasible, s => s = .infeasible
  | _, s => s = .unresolved ∨ s = .budgetExhausted

def Search.grid (s : Search) : Axes := s.axes.map Axis.values

def Search.rows (s : Search) : List Row := s.cells.map Cell.row

/-- The published fields that differ from the recomputed report. A search stopped by its center
budget says so in both statuses, and an unresolved center is repeated in the robust status. -/
def Search.differences (s : Search) (r : Report) : List Field :=
  [(Field.total, decide (s.total = r.total)),
    (.evaluated, decide (s.evaluated = r.checked)),
    (.feasible, decide (s.feasible = s.rows.countP fun r => r.center matches .pass _)),
    (.pointwiseStatus, r.center.allows s.pointwiseStatus &&
      decide (s.pointwiseStatus = .budgetExhausted ↔ r.checked < r.total)),
    (.pointwise, decide (s.pointwise = r.center.winner)),
    (.robustStatus, r.box.allows s.robustStatus &&
      decide (s.pointwiseStatus = .optimal ∨ s.robustStatus = s.pointwiseStatus)),
    (.robust, decide (s.robust = r.box.winner)),
    (.robustBound, decide (s.robustBound = r.box.bound))].filterMap
      fun (field, same) => if same then none else some field

def Search.replay (s : Search) : Except Refusal (List Field) :=
  (check s.objective s.grid s.rows).map s.differences

/-- What the published fields say about the settings of the requested grid. -/
structure Search.Claims (s : Search) (t : Truth) : Prop where
  total : s.total = (Grid.grid s.grid).length
  evaluated : s.evaluated = s.cells.length
  /-- `optimal` names the first-ranked passing center and its score. -/
  pointwise_optimal : s.pointwiseStatus = .optimal → ∃ p v, s.pointwise = some (p, v) ∧
    Best s.objective s.grid t.center t.score p ∧ t.score p = v
  pointwise_infeasible : s.pointwiseStatus = .infeasible →
    s.pointwise = none ∧ ∀ q, OnGrid s.grid q → ¬t.center q
  /-- Under any status, a named setting passes and its published score is right. -/
  pointwise_passes : ∀ p v, s.pointwise = some (p, v) →
    OnGrid s.grid p ∧ t.center p ∧ t.score p = v
  /-- `optimal` names the first-ranked setting whose whole box passes. -/
  robust_optimal : s.robustStatus = .optimal → ∃ p v, s.robust = some (p, v) ∧
    s.robustBound = some v ∧ Best s.objective s.grid t.box t.score p ∧ t.score p = v
  robust_infeasible : s.robustStatus = .infeasible →
    s.robust = none ∧ s.robustBound = none ∧ ∀ q, OnGrid s.grid q → ¬t.box q
  robust_passes : ∀ p v, s.robust = some (p, v) → OnGrid s.grid p ∧ t.box p ∧ t.score p = v
  /-- Under any status, no setting whose box passes scores better than a published bound. -/
  robust_bound : Bounds s.objective s.grid t.box t.score s.robustBound

private theorem Answer.Means.passes {o axes ok score items} {a : Answer}
    (h : a.Means o axes ok score items) {p v} (w : a.winner = some (p, v)) :
    OnGrid axes p ∧ ok p ∧ score p = v := by
  cases a <;> simp only [Answer.winner, Option.some.injEq, Prod.mk.injEq, reduceCtorEq] at w
  · obtain ⟨rfl, rfl⟩ := w
    exact ⟨h.1.1, h.1.2.1, h.2.1⟩
  · obtain ⟨rfl, rfl⟩ := w
    exact ⟨h.1, h.2.2.1, h.2.2.2.1⟩

private theorem Answer.Means.bounds {o axes ok score items} {a : Answer}
    (h : a.Means o axes ok score items) : Bounds o axes ok score a.bound := by
  cases a with
  | best p v =>
    rintro b ⟨⟩ q hq okq better
    obtain ⟨⟨_, _, first⟩, same, _⟩ := h
    by_cases e : q = p
    · subst e; rw [same] at better; cases o <;> exact Std.lt_irrefl better
    · rcases first q hq okq e with lead | ⟨tie, _⟩
      · rw [same] at lead; cases o <;> exact Std.lt_irrefl (Std.lt_trans lead better)
      · rw [← tie, same] at better; cases o <;> exact Std.lt_irrefl better
  | provisional => exact h.2.2.2.2.2.2.2.2
  | undecided => exact h.2.2.2
  | infeasible => exact fun _ e => nomatch e

private theorem Answer.Means.optimal {o axes ok score items} {a : Answer}
    (h : a.Means o axes ok score items) (fits : a.allows .optimal) :
    ∃ p v, a.winner = some (p, v) ∧ a.bound = some v ∧ Best o axes ok score p ∧ score p = v := by
  cases a <;> simp [Answer.allows] at fits
  exact ⟨_, _, rfl, rfl, h.1, h.2.1⟩

private theorem Answer.Means.infeasible {o axes ok score items} {a : Answer}
    (h : a.Means o axes ok score items) (fits : a.allows .infeasible) :
    a.winner = none ∧ a.bound = none ∧ ∀ q, OnGrid axes q → ¬ok q := by
  cases a <;> simp [Answer.allows] at fits
  exact ⟨rfl, rfl, h.1⟩

/-- **What an empty list of differences proves.** The published fields are true in every world that
agrees with the recorded outcomes. `t.score` is the reported score, read as an exact rational. -/
theorem replay_sound (t : Truth) {s : Search} (same : s.replay = .ok [])
    (holds : ∀ c ∈ s.cells, c.row.Holds t) : s.Claims t := by
  unfold Search.replay at same
  cases found : check s.objective s.grid s.rows with
  | error e => simp [found, Except.map] at same
  | ok r =>
    have none : s.differences r = [] := by simpa [found, Except.map] using same
    obtain ⟨center, box, checked, total⟩ := check_sound t found (by simpa [Search.rows] using holds)
    simp only [Search.differences, List.filterMap_eq_nil_iff, List.forall_mem_cons,
      ite_eq_left_iff, reduceCtorEq, imp_false, Bool.not_eq_true, Bool.not_eq_false,
      Bool.and_eq_true, decide_eq_true_eq] at none
    obtain ⟨sameTotal, sameEvaluated, _, ⟨centerFits, _⟩, samePointwise, ⟨boxFits, _⟩, sameRobust,
      sameBound, _⟩ := none
    exact {
      total := sameTotal.trans total
      evaluated := by rw [sameEvaluated, checked, Search.rows, List.length_map]
      pointwise_optimal := fun e =>
        have ⟨p, v, w, _, best⟩ := center.optimal (e ▸ centerFits)
        ⟨p, v, samePointwise.trans w, best⟩
      pointwise_infeasible := fun e =>
        have ⟨w, _, no⟩ := center.infeasible (e ▸ centerFits)
        ⟨samePointwise.trans w, no⟩
      pointwise_passes := fun _ _ w => center.passes (samePointwise ▸ w)
      robust_optimal := fun e =>
        have ⟨p, v, w, b, best⟩ := box.optimal (e ▸ boxFits)
        ⟨p, v, sameRobust.trans w, sameBound.trans b, best⟩
      robust_infeasible := fun e =>
        have ⟨w, b, no⟩ := box.infeasible (e ▸ boxFits)
        ⟨sameRobust.trans w, sameBound.trans b, no⟩
      robust_passes := fun _ _ w => box.passes (sameRobust ▸ w)
      robust_bound := sameBound ▸ box.bounds }

end Spike.Grid
