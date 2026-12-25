import GridRegret

open Std
namespace Spike.Grid

deriving instance DecidableEq for Except

private theorem near_of_grid {axes : Axes} {ok : Setting → Prop} {reported exact err : Setting → Rat}
    (h : ∀ q ∈ grid axes, reported q - err q ≤ exact q ∧ exact q ≤ reported q + err q) :
    Near axes ok reported exact err := fun q hq _ => h q (mem_grid.mpr hq)

private def two : Axes := [[0, 1]]
private def at2 (x y : Rat) (p : Setting) : Rat := if p = [0] then x else y

/-- Both settings pass, with reported scores `x` and `y`. -/
private def world (x y : Rat) : Truth := ⟨fun _ => True, fun _ => True, at2 x y, fun _ _ => trivial⟩
private def scan2 (x y : Rat) : List Row := [⟨[0], .pass x, .pass⟩, ⟨[1], .pass y, .pass⟩]

private theorem scan2_holds (x y : Rat) : ∀ r ∈ scan2 x y, r.Holds (world x y) := by
  intro r hr
  simp only [scan2, List.mem_cons, List.not_mem_nil, or_false] at hr
  rcases hr with rfl | rfl <;> simp [Row.Holds, Outcome.Holds, world, at2]

private def tenth : Setting → Rat := fun _ => 1/10

private theorem winner_two {o : Objective} {x y : Rat} (h : Better o y x) :
    Winner o two (fun _ => True) (at2 x y) [1] := by
  refine ⟨mem_grid.mp (by decide +kernel), trivial, fun q hq _ ne => ?_⟩
  have mem : q ∈ [[0], [1]] := (by decide +kernel : grid two = [[0], [1]]) ▸ mem_grid.mpr hq
  simp only [List.mem_cons, List.not_mem_nil, or_false] at mem
  rcases mem with rfl | rfl
  · simpa [at2] using h
  · exact absurd rfl ne

/-! ### A reported tie hides a different true best, and the regret bound is attained -/

/-- The accepted scan picks `[0]`. `[1]` is the one true best, by exactly the two errors. -/
theorem tie_flip :
    check .maximize two (scan2 1 1) = .ok ⟨.best [0] 1, .best [0] 1, 2, 2⟩ ∧
    Near two (world 1 1).center (world 1 1).score (at2 (9/10) (11/10)) tenth ∧
    Winner .maximize two (world 1 1).center (at2 (9/10) (11/10)) [1] ∧
    gain .maximize (at2 (9/10) (11/10) [0]) (at2 (9/10) (11/10) [1]) = tenth [0] + tenth [1] :=
  ⟨by decide +kernel, near_of_grid (by decide +kernel), winner_two (by decide +kernel),
    by decide +kernel⟩

theorem tie_flip_min :
    check .minimize two (scan2 1 1) = .ok ⟨.best [0] 1, .best [0] 1, 2, 2⟩ ∧
    Near two (world 1 1).center (world 1 1).score (at2 (11/10) (9/10)) tenth ∧
    Winner .minimize two (world 1 1).center (at2 (11/10) (9/10)) [1] ∧
    gain .minimize (at2 (11/10) (9/10) [0]) (at2 (11/10) (9/10) [1]) = tenth [0] + tenth [1] :=
  ⟨by decide +kernel, near_of_grid (by decide +kernel), winner_two (by decide +kernel),
    by decide +kernel⟩

/-- A strict reported lead of 1/10 can also be reversed. -/
theorem lead_flip :
    check .maximize two (scan2 (11/10) 1) = .ok ⟨.best [0] (11/10), .best [0] (11/10), 2, 2⟩ ∧
    Near two (world (11/10) 1).center (world (11/10) 1).score (at2 1 (11/10)) tenth ∧
    Winner .maximize two (world (11/10) 1).center (at2 1 (11/10)) [1] :=
  ⟨by decide +kernel, near_of_grid (by decide +kernel), winner_two (by decide +kernel)⟩

/-! ### Separated ranges prove the true best, for every exact score within the errors -/

example (exact : Setting → Rat)
    (near : Near two (world 2 1).center (world 2 1).score exact fun _ => 2/5) :
    Winner .maximize two (world 2 1).center exact [0] :=
  have run : check .maximize two (scan2 2 1) = .ok ⟨.best [0] 2, .best [0] 2, 2, 2⟩ := by
    decide +kernel
  ((check_certified _ run (scan2_holds 2 1)).1 _ _ rfl near).winner (by decide +kernel)

example (exact : Setting → Rat)
    (near : Near two (world 2 1).box (world 2 1).score exact fun _ => 2/5) :
    Winner .minimize two (world 2 1).box exact [1] :=
  have run : check .minimize two (scan2 2 1) = .ok ⟨.best [1] 1, .best [1] 1, 2, 2⟩ := by
    decide +kernel
  ((check_certified _ run (scan2_holds 2 1)).2 _ _ rfl near).winner (by decide +kernel)

/-! ### Controls -/

private def judge (o : Objective) (err : Setting → Rat) (rows : List Row) :
    Option (Option (Rat × Bool) × Option (Rat × Bool)) :=
  match check o two rows with
  | .ok rep => some (assess o err (entries two rows Row.center) rep.center,
      assess o err (entries two rows Row.boxOutcome) rep.box)
  | .error _ => none

private def same (x : α) : Option (α × α) := some (x, x)

#guard judge .maximize tenth (scan2 1 1) = same (some (1/5, false))
#guard judge .minimize tenth (scan2 1 1) = same (some (1/5, false))
#guard judge .maximize tenth (scan2 (11/10) 1) = same (some (1/10, false))
#guard judge .maximize (fun _ => 2/5) (scan2 2 1) = same (some (0, true))
#guard judge .minimize (fun _ => 2/5) (scan2 2 1) = same (some (0, true))
-- Ranges that touch at one point do not separate. The regret is still zero.
#guard judge .maximize (fun _ => 1/2) (scan2 2 1) = same (some (0, false))
-- Errors differ by setting.
#guard judge .maximize (at2 0 3) (scan2 2 1) = same (some (2, false))
#guard judge .minimize (at2 3 0) (scan2 2 1) = same (some (2, false))
-- Exact scores leave no regret, but an exact tie has no one true best.
#guard judge .maximize (fun _ => 0) (scan2 1 1) = same (some (0, false))
-- A failed setting is no rival. An unresolved one is, at its known score.
#guard judge .maximize tenth [⟨[0], .pass 1, .pass⟩, ⟨[1], .pass 1, .fail⟩] =
  some (some (1/5, false), some (0, true))
#guard judge .maximize tenth [⟨[0], .pass 1, .pass⟩, ⟨[1], .unresolved (some 1), .unresolved⟩] =
  same (some (1/5, false))
-- Without a proven choice there is nothing to assess.
#guard judge .maximize tenth ((scan2 1 1).take 1) = same none
#guard judge .maximize tenth [⟨[0], .fail, .fail⟩, ⟨[1], .fail, .fail⟩] = same none

/-- info: 'Spike.Grid.check_certified' depends on axioms: [propext, Classical.choice, Quot.sound] -/
#guard_msgs in #print axioms check_certified
/-- info: 'Spike.Grid.worst_attained' depends on axioms: [propext, Classical.choice, Quot.sound] -/
#guard_msgs in #print axioms worst_attained
/-- info: 'Spike.Grid.separation_needed' depends on axioms: [propext, Classical.choice, Quot.sound] -/
#guard_msgs in #print axioms separation_needed
/-- info: 'Spike.Grid.tie_flip' depends on axioms: [propext, Classical.choice, Quot.sound] -/
#guard_msgs in #print axioms tie_flip
/-- info: 'Spike.Grid.tie_flip_min' depends on axioms: [propext, Classical.choice, Quot.sound] -/
#guard_msgs in #print axioms tie_flip_min
/-- info: 'Spike.Grid.lead_flip' depends on axioms: [propext, Classical.choice, Quot.sound] -/
#guard_msgs in #print axioms lead_flip

end Spike.Grid
