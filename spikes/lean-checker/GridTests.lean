import Grid

open Std
namespace Spike.Grid

/-! ### The specification has one answer, and an open answer is needed -/

theorem best_unique {o axes ok score p q} (hp : Best o axes ok score p)
    (hq : Best o axes ok score q) : p = q := by
  refine Classical.byContradiction fun ne => ?_
  have a := hp.2.2 q hq.1 hq.2.1 (Ne.symm ne)
  have b := hq.2.2 p hp.1 hp.2.1 ne
  have asym : ¬(p < q ∧ q < p) := fun h => Std.lt_irrefl (Std.lt_trans h.1 h.2)
  cases o <;> simp only [Leads, Better] at a b <;> grind

private theorem unique {l : List (α × β)} (h : (l.map (·.1)).Nodup) {a : α} {x y : β}
    (hx : (a, x) ∈ l) (hy : (a, y) ∈ l) : x = y := by
  induction l with
  | nil => contradiction
  | cons z l ih =>
    simp only [List.map_cons, List.nodup_cons, List.mem_map] at h
    rcases List.mem_cons.mp hx with ex | mx <;> rcases List.mem_cons.mp hy with ey | my
    · exact congrArg Prod.snd (ex.trans ey.symm)
    · exact absurd ⟨_, my, (congrArg Prod.fst ex : a = z.1)⟩ h.1
    · exact absurd ⟨_, mx, (congrArg Prod.fst ey : a = z.1)⟩ h.1
    · exact ih h.2 mx my

/-- Settings listed in a scanned certificate are distinct. -/
theorem entries_nodup {axes : Axes} {rows : List Row} (f : Row → Outcome) (h : Ordered axes)
    (scan : rows.map (·.point) = firsts rows.length axes) :
    ((entries axes rows f).map (·.1)).Nodup := by
  have all : (entries axes rows f).map (·.1) = (grid axes).take (rows.length + 1) := by
    have split := List.take_append_drop rows.length ((grid axes).take (rows.length + 1))
    rw [List.take_take, Nat.min_eq_left (Nat.le_succ _), ← firsts_eq, ← scan] at split
    simpa [entries, firsts_eq, Function.comp_def] using split
  rw [all]
  refine ((grid_sorted h).sublist (List.take_sublist _ _)).imp ?_
  rintro p _ lt rfl
  exact Std.lt_irrefl lt

private def beat : Objective → Rat → Rat
  | .maximize, v => v + 1
  | .minimize, v => v - 1

/-- A named rival is a real obstacle. Some world agrees with every outcome, and there the
rival satisfies the requirement and ranks before the provisional choice. -/
theorem rival_can_win {o ok score p v r b} {items : List Item} (distinct : (items.map (·.1)).Nodup)
    (holds : ∀ i ∈ items, i.2.Holds ok score i.1) (won : (p, .pass v) ∈ items)
    (rival : (r, .unresolved b) ∈ items) (ahead : Ahead o (r, b) (p, some v)) :
    ∃ ok' score', (∀ i ∈ items, i.2.Holds ok' score' i.1) ∧ ok' r ∧ Leads o score' r p := by
  have only {x} (h : (r, x) ∈ items) : x = .unresolved b := unique distinct h rival
  have ne : p ≠ r := by
    intro e
    subst e
    cases only won
  have hv : score p = v := (holds _ won).2
  refine ⟨fun q => q = r ∨ ok q, fun q => if q = r ∧ b = none then beat o v else score q,
    ?_, .inl rfl, ?_⟩
  · rintro ⟨q, x⟩ hx
    have hold := holds _ hx
    by_cases e : q = r
    · subst e
      cases only hx
      intro w hw
      simpa [hw] using hold w hw
    · cases x <;> simp_all [Outcome.Holds]
  · cases b with
    | none => cases o <;> simp [Leads, Better, beat, ne, hv] <;> grind
    | some w =>
      have hw : score r = w := holds _ rival w rfl
      simpa [Leads, Ahead, hv, hw] using ahead

/-- A provisional answer to a certificate is never needlessly cautious. -/
theorem provisional_needed (f : Row → Outcome) {o axes rows ok score p v r b}
    (h : Ordered axes) (scan : rows.map (·.point) = firsts rows.length axes)
    (holds : ∀ x ∈ rows, (f x).Holds ok score x.point)
    (answer : select o (entries axes rows f) = .provisional p v r b) :
    ∃ ok' score', (∀ x ∈ rows, (f x).Holds ok' score' x.point) ∧ ok' r ∧ Leads o score' r p := by
  have each : ∀ i ∈ entries axes rows f, i.2.Holds ok score i.1 := by
    intro i hi
    rcases List.mem_append.mp hi with m | m <;> obtain ⟨x, hx, rfl⟩ := List.mem_map.mp m
    · exact holds x hx
    · exact fun _ e => nomatch e
  have cover := entries_cover f scan
  have means := select_sound o each cover.1 cover.2.1
  rw [answer] at means
  obtain ⟨_, won, _, _, _, _, rival, ahead, _⟩ := means
  obtain ⟨ok', score', all, wins, leads⟩ :=
    rival_can_win (entries_nodup f h scan) each won rival ahead
  exact ⟨ok', score', fun x hx => all _ (List.mem_append_left _ (List.mem_map_of_mem hx)),
    wins, leads⟩

def Answer.conclusive : Answer → Prop
  | .best .. | .infeasible => True
  | _ => False

private theorem blank_open {o axes ok score a r} {items : List Item}
    (means : Answer.Means o axes ok score items a) (blank : (r, .unresolved none) ∈ items) :
    ¬a.conclusive := by
  cases a <;> simp only [Answer.conclusive, not_true, not_false_eq_true]
  · exact means.2.2 r blank
  · exact means.2 r blank

/-- A proven choice or proven infeasibility needs a row for every grid setting. -/
theorem conclusive_complete (t : Truth) {o axes rows rep} (ok : check o axes rows = .ok rep)
    (holds : ∀ r ∈ rows, r.Holds t) (done : rep.center.conclusive ∨ rep.box.conclusive) :
    rows.map (·.point) = grid axes := by
  have sound := check_sound t ok holds
  have scan : rows.map (·.point) = firsts rows.length axes := by
    simp only [check] at ok
    split at ok <;> try contradiction
    split at ok <;> trivial
  by_cases short : rows.length < size axes
  · obtain ⟨_, hc⟩ := (entries_cover Row.center scan).2.2 short
    obtain ⟨_, hb⟩ := (entries_cover Row.boxOutcome scan).2.2 short
    exact (done.elim (blank_open sound.1 hc) (blank_open sound.2.1 hb)).elim
  · rw [scan, firsts_eq, List.take_of_length_le (by rw [size_eq]; omega)]

/-! ### Controls -/

deriving instance DecidableEq for Except

private def gives (o : Objective) (axes : Axes) (rows : List Row) (c b : Answer)
    (n total : Nat) : Bool :=
  check o axes rows = .ok ⟨c, b, n, total⟩

private def refuses (axes : Axes) (rows : List Row) (why : Refusal) : Bool :=
  check .maximize axes rows = .error why

private def square : Axes := [[0, 1/2], [-1, 3]]
private def a : Setting := [0, -1]
private def b : Setting := [0, 3]
private def c : Setting := [1/2, -1]
private def d : Setting := [1/2, 3]

#guard grid square = [a, b, c, d]
#guard (List.range 6).all fun n => firsts n square = (grid square).take n

-- The best center loses its box, so the two choices differ.
private def full : List Row :=
  [⟨a, .pass 2, .pass⟩, ⟨b, .pass 5, .fail⟩, ⟨c, .pass (9/2), .pass⟩, ⟨d, .fail, .unresolved⟩]
#guard gives .maximize square full (.best b 5) (.best c (9/2)) 4 4
#guard gives .minimize square full (.best a 2) (.best a 2) 4 4

-- An exact tie goes to the earlier setting. A difference of 10⁻³⁰ is not a tie.
private def tie (v : Rat) : List Row :=
  [⟨a, .fail, .fail⟩, ⟨b, .pass (1/3), .pass⟩, ⟨c, .pass v, .pass⟩, ⟨d, .pass 0, .pass⟩]
#guard gives .maximize square (tie (1/3)) (.best b (1/3)) (.best b (1/3)) 4 4
#guard gives .maximize square (tie (1/3 + 1/10^30)) (.best c (1/3 + 1/10^30))
  (.best c (1/3 + 1/10^30)) 4 4

-- An unresolved box blocks the choice from ahead or from an earlier tie, but not from behind.
private def boxes (x y : Rat) (s : Status) : List Row :=
  [⟨a, .pass x, s⟩, ⟨b, .pass 3, .pass⟩, ⟨c, .pass y, s⟩, ⟨d, .fail, .fail⟩]
#guard gives .maximize square (boxes 4 1 .unresolved) (.best a 4) (.provisional b 3 a (some 4)) 4 4
#guard gives .maximize square (boxes 3 1 .unresolved) (.best a 3) (.provisional b 3 a (some 3)) 4 4
#guard gives .maximize square (boxes 1 3 .unresolved) (.best b 3) (.best b 3) 4 4
#guard gives .maximize square (boxes 4 6 .unresolved) (.best c 6) (.provisional b 3 c (some 6)) 4 4
#guard gives .maximize square (boxes 4 6 .fail) (.best c 6) (.best b 3) 4 4

-- An unresolved center blocks both choices unless its score is known to rank behind.
private def center (s : Option Rat) (box : Status) : List Row :=
  [⟨a, .pass 1, .pass⟩, ⟨b, .pass 3, .pass⟩, ⟨c, .unresolved s, box⟩, ⟨d, .fail, .fail⟩]
#guard gives .maximize square (center none .unresolved) (.provisional b 3 c none)
  (.provisional b 3 c none) 4 4
#guard gives .maximize square (center (some 4) .unresolved) (.provisional b 3 c (some 4))
  (.provisional b 3 c (some 4)) 4 4
#guard gives .maximize square (center (some 2) .unresolved) (.best b 3) (.best b 3) 4 4
#guard gives .minimize square (center (some 2) .unresolved) (.best a 1) (.best a 1) 4 4
-- A violation elsewhere in the box settles the box without settling its center.
#guard gives .maximize square (center none .fail) (.provisional b 3 c none) (.best b 3) 4 4

-- A partial scan never proves a choice or infeasibility.
#guard gives .maximize square (full.take 3) (.provisional b 5 d none) (.provisional c (9/2) d none) 3 4
#guard gives .maximize square [] (.undecided a none) (.undecided a none) 0 4
private def failed : List Row := (grid square).map (⟨·, .fail, .fail⟩)
#guard gives .maximize square failed .infeasible .infeasible 4 4
#guard gives .maximize square (failed.take 3) (.undecided d none) (.undecided d none) 3 4
#guard gives .maximize square (failed.take 3 ++ [⟨d, .unresolved (some 7), .unresolved⟩])
  (.undecided d (some 7)) (.undecided d (some 7)) 4 4
-- Every center can pass while no box does.
#guard gives .maximize square ((grid square).map (⟨·, .pass 1, .fail⟩)) (.best a 1) .infeasible 4 4

-- A grid of 10¹² settings is checked without being built.
private def wide : Axes := List.replicate 6 ((List.range 100).map fun i : Nat => (i : Rat))
#guard gives .minimize wide [⟨[0, 0, 0, 0, 0, 0], .pass 1, .pass⟩, ⟨[0, 0, 0, 0, 0, 1], .fail, .fail⟩]
  (.provisional [0, 0, 0, 0, 0, 0] 1 [0, 0, 0, 0, 0, 2] none)
  (.provisional [0, 0, 0, 0, 0, 0] 1 [0, 0, 0, 0, 0, 2] none) 2 (10^12)

-- Omitted, swapped, repeated, extra and invented settings are refused where they start.
private def rows (ps : List Setting) : List Row := ps.map (⟨·, .pass 0, .pass⟩)
#guard refuses square (rows [a, c, d]) (.coverage 1)
#guard refuses square (rows [b, c, d]) (.coverage 0)
#guard refuses square (rows [a, b, d, c]) (.coverage 2)
#guard refuses square (rows [a, b, b, c, d]) (.coverage 2)
#guard refuses square (rows [a, b, c, d, d]) (.coverage 4)
#guard refuses square (rows [a, b, c, [1/2, 2]]) (.coverage 3)
#guard refuses square (rows [a, b, c, [1/2]]) (.coverage 3)
#guard refuses [[0, 1], []] [] .axes
#guard refuses [[1, 0]] (rows [[1], [0]]) .axes
#guard refuses [[0, 0]] (rows [[0], [0]]) .axes
#guard refuses square [⟨a, .fail, .pass⟩] (.outcome a)
#guard refuses square [⟨a, .unresolved (some 1), .pass⟩] (.outcome a)

/-! ### Use with a stated requirement -/

-- A setting must stay at most 2. Its box extends 1/2 to each side.
private def line : Truth where
  center p := ∀ x ∈ p, x ≤ 2
  box p := ∀ x ∈ p, ∀ y, x - 1/2 ≤ y → y ≤ x + 1/2 → y ≤ 2
  score p := p.headD 0
  inside p h x hx := h x hx x (by grind) (by grind)

private def scan : List Row :=
  [⟨[0], .pass 0, .pass⟩, ⟨[1], .pass 1, .pass⟩, ⟨[2], .pass 2, .fail⟩, ⟨[3], .fail, .fail⟩]

private theorem scan_holds : ∀ r ∈ scan, r.Holds line := by
  intro r hr
  simp only [scan, List.mem_cons, List.not_mem_nil, or_false] at hr
  rcases hr with rfl | rfl | rfl | rfl <;> simp [Row.Holds, Outcome.Holds, line]
  · grind
  · grind
  · exact ⟨5/2, by grind⟩
  · grind

example : Best .maximize [[0, 1, 2, 3]] line.center line.score [2] ∧
    Best .maximize [[0, 1, 2, 3]] line.box line.score [1] :=
  have ok : check .maximize [[0, 1, 2, 3]] scan = .ok ⟨.best [2] 2, .best [1] 1, 4, 4⟩ := by
    decide +kernel
  have sound := check_sound line ok scan_holds
  ⟨sound.1.1, sound.2.1.1⟩

/-- info: 'Spike.Grid.check_sound' depends on axioms: [propext, Classical.choice, Quot.sound] -/
#guard_msgs in #print axioms check_sound
/-- info: 'Spike.Grid.provisional_needed' depends on axioms: [propext, Classical.choice, Quot.sound] -/
#guard_msgs in #print axioms provisional_needed
/-- info: 'Spike.Grid.conclusive_complete' depends on axioms: [propext, Classical.choice, Quot.sound] -/
#guard_msgs in #print axioms conclusive_complete
/-- info: 'Spike.Grid.best_unique' depends on axioms: [propext, Classical.choice, Quot.sound] -/
#guard_msgs in #print axioms best_unique

end Spike.Grid
