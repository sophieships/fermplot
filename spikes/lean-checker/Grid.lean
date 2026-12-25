import Std

/-!
Certified choice on a finite rectangular grid.

`check` recomputes the grid from its axes. It refuses an omitted, repeated, moved or invented
setting and leaves the choice open when the scan stops early. The outcomes at each setting
are hypotheses (`Row.Holds`) that other modules must establish.
-/

open Std
namespace Spike.Grid

abbrev Setting := List Rat
abbrev Axes := List (List Rat)

/-! ### Coverage -/

/-- Settings of a rectangular grid. The last axis changes fastest. -/
def grid : Axes → List Setting
  | [] => [[]]
  | a :: rest => a.flatMap fun x => (grid rest).map (x :: ·)

/-- One listed value from each axis, stated without reference to `grid`. -/
def OnGrid (axes : Axes) (p : Setting) : Prop :=
  p.length = axes.length ∧ ∀ i (hp : i < p.length) (ha : i < axes.length), p[i] ∈ axes[i]

theorem mem_grid {axes p} : p ∈ grid axes ↔ OnGrid axes p := by
  induction axes generalizing p with
  | nil => cases p <;> simp [grid, OnGrid]
  | cons a rest ih =>
    cases p with
    | nil => simp [grid, OnGrid]
    | cons x q =>
      rw [show x :: q ∈ grid (a :: rest) ↔ x ∈ a ∧ q ∈ grid rest by simp [grid], ih]
      exact ⟨fun ⟨hx, len, each⟩ => ⟨by simp [len], fun
          | 0, _, _ => hx
          | i + 1, hp, ha => each i (by simpa using hp) (by simpa using ha)⟩,
        fun ⟨len, each⟩ => ⟨each 0 (by simp) (by simp), by simpa using len,
          fun i hp ha => each (i + 1) (by simpa using hp) (by simpa using ha)⟩⟩

abbrev Ordered (axes : Axes) : Prop := ∀ a ∈ axes, a ≠ [] ∧ a.Pairwise (· < ·)

/-- With ascending axes, scan order is strict lexicographic order. -/
theorem grid_sorted {axes : Axes} (h : Ordered axes) :
    (grid axes).Pairwise (· < ·) := by
  induction axes with
  | nil => simp [grid]
  | cons a rest ih =>
    have tail := ih fun b hb => h b (by simp [hb])
    simp only [grid, List.pairwise_flatMap, List.pairwise_map, List.mem_map]
    refine ⟨fun x _ => tail.imp fun lt => List.cons_lt_cons_iff.mpr (.inr ⟨rfl, lt⟩),
      (h a (by simp)).2.imp ?_⟩
    rintro x y lt _ ⟨p, _, rfl⟩ _ ⟨q, _, rfl⟩
    exact List.cons_lt_cons_iff.mpr (.inl lt)

def size (axes : Axes) : Nat := axes.foldr (fun a n => a.length * n) 1

theorem size_eq (axes : Axes) : (grid axes).length = size axes := by
  induction axes with
  | nil => rfl
  | cons a rest ih =>
    simp [grid, size, List.length_flatMap, ih, List.map_const', List.sum_replicate_nat]

private def spread (f : Nat → List Setting) : Nat → List Rat → List Setting
  | 0, _ => []
  | _, [] => []
  | n + 1, x :: xs =>
    let here := (f (n + 1)).map (x :: ·)
    here ++ spread f (n + 1 - here.length) xs

/-- The first `n` settings, without building the whole grid. -/
def firsts : Nat → Axes → List Setting
  | n, [] => [[]].take n
  | n, a :: rest => spread (fun k => firsts k rest) n a

private theorem spread_eq {f : Nat → List Setting} {g : List Setting} (h : ∀ k, f k = g.take k)
    (n : Nat) (xs : List Rat) :
    spread f n xs = (xs.flatMap fun x => g.map (x :: ·)).take n := by
  induction xs generalizing n with
  | nil => cases n <;> simp [spread]
  | cons x xs ih =>
    cases n with
    | zero => simp [spread]
    | succ n =>
      have left : n + 1 - min (n + 1) g.length = n + 1 - g.length := by omega
      simp [spread, h, ih, List.take_append, List.map_take, left]

theorem firsts_eq (n : Nat) (axes : Axes) : firsts n axes = (grid axes).take n := by
  induction axes generalizing n with
  | nil => rfl
  | cons a rest ih => exact spread_eq ih n a

/-! ### Ranking -/

inductive Objective where
  | maximize | minimize
  deriving DecidableEq

def Better : Objective → Rat → Rat → Prop
  | .maximize, a, b => b < a
  | .minimize, a, b => a < b

instance (o : Objective) (a b : Rat) : Decidable (Better o a b) := by
  cases o <;> unfold Better <;> infer_instance

section
variable (o : Objective) (axes : Axes) (ok : Setting → Prop) (score : Setting → Rat)

/-- `p` ranks before `q`: a better score, or an equal score and an earlier grid position. -/
def Leads (p q : Setting) : Prop :=
  Better o (score p) (score q) ∨ (score p = score q ∧ p < q)

/-- The first-ranked setting among those on the grid that satisfy `ok`. -/
def Best (p : Setting) : Prop :=
  OnGrid axes p ∧ ok p ∧ ∀ q, OnGrid axes q → ok q → q ≠ p → Leads o score p q

/-- No setting that satisfies `ok` scores better than the bound. -/
def Bounds (bound : Option Rat) : Prop :=
  ∀ b, bound = some b → ∀ q, OnGrid axes q → ok q → ¬Better o (score q) b

end

abbrev Rank := Setting × Option Rat

/-- An unknown score may be arbitrarily good, so it ranks before every known score. -/
def Ahead (o : Objective) : Rank → Rank → Prop
  | (p, none), (q, none) => p < q
  | (_, none), (_, some _) => True
  | (_, some _), (_, none) => False
  | (p, some v), (q, some w) => Better o v w ∨ (v = w ∧ p < q)

instance (o : Objective) (a b : Rank) : Decidable (Ahead o a b) := by
  unfold Ahead; split <;> infer_instance

variable {o : Objective}

private theorem ahead_order (a b c : Rank) : ¬(Ahead o a b ∧ Ahead o b a) ∧
    (a.1 ≠ b.1 → ¬Ahead o a b → Ahead o b a) ∧ (Ahead o a c → Ahead o a b ∨ Ahead o b c) := by
  obtain ⟨p, _ | v⟩ := a <;> obtain ⟨q, _ | w⟩ := b <;> obtain ⟨r, _ | u⟩ := c <;>
    cases o <;> simp only [Ahead, Better] <;>
    have tri : p < q ∨ p = q ∨ q < p := Std.lt_trichotomy p q <;>
    have asym : ¬(p < q ∧ q < p) := (fun h => Std.lt_irrefl (Std.lt_trans h.1 h.2)) <;>
    have trans : q < p → p < r → q < r := Std.lt_trans <;> grind

private theorem ahead_asymm {a b : Rank} (h : Ahead o a b) : ¬Ahead o b a :=
  fun k => (ahead_order a b a).1 ⟨h, k⟩

private def front (o : Objective) (key : α → Rank) : List α → Option α
  | [] => none
  | x :: xs =>
    match front o key xs with
    | none => some x
    | some y => if Ahead o (key y) (key x) then some y else some x

private theorem front_none {key : α → Rank} {l : List α} (h : front o key l = none) : l = [] := by
  cases l with
  | nil => rfl
  | cons x xs => simp only [front] at h; split at h <;> (try split at h) <;> contradiction

private theorem front_some {key : α → Rank} {l y} (h : front o key l = some y) :
    y ∈ l ∧ ∀ x ∈ l, ¬Ahead o (key x) (key y) := by
  induction l generalizing y with
  | nil => contradiction
  | cons x xs ih =>
    have self : ¬Ahead o (key x) (key x) := fun a => ahead_asymm a a
    simp only [front] at h
    split at h
    · rename_i none
      cases h
      simp [front_none none, self]
    · rename_i z hz
      have ⟨mem, first⟩ := ih hz
      split at h <;> cases h <;> rename_i lt
      · exact ⟨by simp [mem], fun w hw => (List.mem_cons.mp hw).elim
          (fun e => e ▸ ahead_asymm lt) (first w)⟩
      · exact ⟨by simp, fun w hw => (List.mem_cons.mp hw).elim (fun e => e ▸ self)
          fun hw a => ((ahead_order _ (key z) _).2.2 a).elim (first w hw) lt⟩

/-! ### Choice -/

/-- What was established at one setting. An unresolved setting can still have a known score. -/
inductive Outcome where
  | pass (score : Rat)
  | fail
  | unresolved (score : Option Rat)
  deriving DecidableEq

def Outcome.Holds (ok : Setting → Prop) (score : Setting → Rat) (p : Setting) : Outcome → Prop
  | .pass v => ok p ∧ score p = v
  | .fail => ¬ok p
  | .unresolved s => ∀ v, s = some v → score p = v

abbrev Item := Setting × Outcome

variable {items : List Item}

inductive Answer where
  | best (p : Setting) (score : Rat)
  /-- `p` leads the settings known to pass, but `rival` is unresolved and would rank before it. -/
  | provisional (p : Setting) (score : Rat) (rival : Setting) (bound : Option Rat)
  /-- Nothing is known to pass, and `rival` is unresolved. -/
  | undecided (rival : Setting) (bound : Option Rat)
  | infeasible
  deriving DecidableEq

private def pick (f : Outcome → Option β) (items : List Item) : List (Setting × β) :=
  items.filterMap fun i => (f i.2).map (i.1, ·)

private def passed : Outcome → Option Rat
  | .pass v => some v
  | _ => none

private def unsettled : Outcome → Option (Option Rat)
  | .unresolved s => some s
  | _ => none

def select (o : Objective) (items : List Item) : Answer :=
  match front o (fun i => (i.1, some i.2)) (pick passed items), front o id (pick unsettled items) with
  | none, none => .infeasible
  | none, some (r, s) => .undecided r s
  | some (p, v), none => .best p v
  | some (p, v), some (r, s) => if Ahead o (r, s) (p, some v) then .provisional p v r s else .best p v

def Answer.Means (o : Objective) (axes : Axes) (ok : Setting → Prop)
    (score : Setting → Rat) (items : List Item) : Answer → Prop
  | .best p v => Best o axes ok score p ∧ score p = v ∧ ∀ r, (r, .unresolved none) ∉ items
  | .provisional p v r b =>
    OnGrid axes p ∧ (p, .pass v) ∈ items ∧ ok p ∧ score p = v ∧
      (∀ q w, (q, .pass w) ∈ items → q ≠ p → Leads o score p q) ∧
      OnGrid axes r ∧ (r, .unresolved b) ∈ items ∧ Ahead o (r, b) (p, some v) ∧
      Bounds o axes ok score b
  | .undecided r b =>
    (∀ q w, (q, .pass w) ∉ items) ∧ OnGrid axes r ∧ (r, .unresolved b) ∈ items ∧
      Bounds o axes ok score b
  | .infeasible => (∀ q, OnGrid axes q → ¬ok q) ∧ ∀ r, (r, .unresolved none) ∉ items

private theorem mem_pick {f : Outcome → Option β} {mk : β → Outcome}
    (inv : ∀ x b, f x = some b ↔ x = mk b) {p b} :
    (p, b) ∈ pick f items ↔ (p, mk b) ∈ items := by
  simp only [pick, List.mem_filterMap, Option.map_eq_some_iff, inv]
  refine ⟨?_, fun h => ⟨_, h, b, rfl, rfl⟩⟩
  rintro ⟨⟨q, x⟩, h, c, rfl, e⟩
  cases e
  exact h

private theorem mem_passed {p v} : (p, v) ∈ pick passed items ↔ (p, .pass v) ∈ items :=
  mem_pick (by intro x _; cases x <;> simp [passed])

private theorem mem_open {p s} : (p, s) ∈ pick unsettled items ↔ (p, .unresolved s) ∈ items :=
  mem_pick (by intro x _; cases x <;> simp [unsettled])

private def PassAfter (o : Objective) (items : List Item) (r : Rank) : Prop :=
  ∀ q w, (q, .pass w) ∈ items → ¬Ahead o (q, some w) r

private def OpenAfter (o : Objective) (items : List Item) (r : Rank) : Prop :=
  ∀ q s, (q, .unresolved s) ∈ items → ¬Ahead o (q, s) r

private theorem select_cases (o : Objective) (items : List Item) :
    match select o items with
    | .best p v => (p, .pass v) ∈ items ∧ PassAfter o items (p, some v) ∧
        OpenAfter o items (p, some v)
    | .provisional p v r b => (p, .pass v) ∈ items ∧ PassAfter o items (p, some v) ∧
        (r, .unresolved b) ∈ items ∧ Ahead o (r, b) (p, some v) ∧ OpenAfter o items (r, b)
    | .undecided r b => (∀ q w, (q, .pass w) ∉ items) ∧ (r, .unresolved b) ∈ items ∧
        OpenAfter o items (r, b)
    | .infeasible => (∀ q w, (q, .pass w) ∉ items) ∧ ∀ q s, (q, .unresolved s) ∉ items := by
  rcases hp : front o (fun i => (i.1, some i.2)) (pick passed items) with _ | ⟨p, v⟩ <;>
    rcases hu : front o id (pick unsettled items) with _ | ⟨r, s⟩ <;> simp only [select, hp, hu]
  all_goals first
    | have noPass (q : Setting) (w : Rat) (h : (q, .pass w) ∈ items) : False := by
        simpa [front_none hp] using mem_passed.mpr h
    | have mem := mem_passed.mp (front_some hp).1
      have pass : PassAfter o items (p, some v) :=
        fun q w h => (front_some hp).2 (q, w) (mem_passed.mpr h)
  all_goals first
    | have noOpen (q : Setting) (s : Option Rat) (h : (q, .unresolved s) ∈ items) : False := by
        simpa [front_none hu] using mem_open.mpr h
    | have rmem := mem_open.mp (front_some hu).1
      have rest : OpenAfter o items (r, s) :=
        fun q u h => (front_some hu).2 (q, u) (mem_open.mpr h)
  · exact ⟨noPass, noOpen⟩
  · exact ⟨noPass, rmem, rest⟩
  · exact ⟨mem, pass, fun q s h => (noOpen q s h).elim⟩
  · by_cases a : Ahead o (r, s) (p, some v)
    · rw [ite_eq_left a]
      exact ⟨mem, pass, rmem, a, rest⟩
    · rw [ite_eq_right a]
      exact ⟨mem, pass, fun q u h k => ((ahead_order _ (r, s) _).2.2 k).elim (rest q u h) a⟩

/-- Every grid setting is listed, or one with nothing known stands for the rest. -/
def Covers (axes : Axes) (items : List Item) : Prop :=
  (∀ q, OnGrid axes q → ∃ x, (q, x) ∈ items) ∨ ∃ r, (r, .unresolved none) ∈ items

theorem select_sound (o : Objective) {axes ok score items}
    (holds : ∀ i ∈ items, i.2.Holds ok score i.1)
    (listed : ∀ i ∈ items, OnGrid axes i.1) (cover : Covers axes items) :
    (select o items).Means o axes ok score items := by
  have candidate : ∀ q, OnGrid axes q → ok q → (q, .pass (score q)) ∈ items ∨
      (q, .unresolved (some (score q))) ∈ items ∨ ∃ r, (r, .unresolved none) ∈ items := by
    intro q hq okq
    rcases cover with all | blank
    · obtain ⟨x, hx⟩ := all q hq
      have hold := holds _ hx
      rcases x with v | _ | _ | v
      · exact .inl (hold.2 ▸ hx)
      · exact absurd okq hold
      · exact .inr (.inr ⟨q, hx⟩)
      · exact .inr (.inl (hold v rfl ▸ hx))
    · exact .inr (.inr blank)
  have lead {p q : Setting} {v w : Rat} (hp : score p = v) (hq : score q = w)
      (h : ¬Ahead o (q, some w) (p, some v)) (ne : q ≠ p) : Leads o score p q := by
    subst hp hq
    exact (ahead_order _ _ (p, none)).2.1 ne h
  have bounded {r : Setting} {s : Option Rat}
      (pass : PassAfter o items (r, s)) (rest : OpenAfter o items (r, s)) :
      Bounds o axes ok score s := by
    rintro b rfl q hq okq better
    rcases candidate q hq okq with h | h | ⟨z, h⟩
    · exact pass _ _ h (.inl better)
    · exact rest _ _ h (.inl better)
    · exact rest _ _ h trivial
  have found := select_cases o items
  split at found <;> rename_i eq <;> rw [eq]
  · rename_i p v
    obtain ⟨mem, pass, rest⟩ := found
    have hp := holds _ mem
    refine ⟨⟨listed _ mem, hp.1, fun q hq okq ne => ?_⟩, hp.2, fun z h => rest _ _ h trivial⟩
    rcases candidate q hq okq with h | h | ⟨z, h⟩
    · exact lead hp.2 rfl (pass _ _ h) ne
    · exact lead hp.2 rfl (rest _ _ h) ne
    · exact absurd trivial (rest _ _ h)
  · rename_i p v r b
    obtain ⟨mem, pass, rmem, ahead, rest⟩ := found
    have hp := holds _ mem
    exact ⟨listed _ mem, mem, hp.1, hp.2,
      fun q w h ne => lead hp.2 (holds _ h).2 (pass q w h) ne, listed _ rmem, rmem, ahead,
      bounded (fun q w h a => ((ahead_order _ (p, some v) _).2.2 a).elim (pass q w h)
        (ahead_asymm ahead)) rest⟩
  · obtain ⟨none, rmem, rest⟩ := found
    exact ⟨none, listed _ rmem, rmem, bounded (fun q w h => absurd h (none q w)) rest⟩
  · obtain ⟨none, closed⟩ := found
    refine ⟨fun q hq okq => ?_, fun z => closed z _⟩
    rcases candidate q hq okq with h | h | ⟨z, h⟩
    · exact none _ _ h
    · exact closed _ _ h
    · exact closed _ _ h

/-! ### Certificates -/

inductive Status where
  | pass | fail | unresolved
  deriving DecidableEq

structure Row where
  point : Setting
  center : Outcome
  box : Status

/-- A box contains its center, so it fails with the center and is ranked by the center's score. -/
def Row.boxOutcome (r : Row) : Outcome :=
  match r.center, r.box with
  | .fail, _ | _, .fail => .fail
  | .pass v, .pass => .pass v
  | .pass v, .unresolved => .unresolved (some v)
  | .unresolved s, _ => .unresolved s

def Row.coherent (r : Row) : Bool :=
  match r.center, r.box with
  | .pass _, _ => true
  | _, b => b != .pass

/-- What the outcomes describe. `score` is always the score at the center. -/
structure Truth where
  center : Setting → Prop
  box : Setting → Prop
  score : Setting → Rat
  inside : ∀ p, box p → center p

def Row.Holds (t : Truth) (r : Row) : Prop :=
  r.center.Holds t.center t.score r.point ∧ (r.box = .pass → t.box r.point) ∧
    (r.box = .fail → ¬t.box r.point)

inductive Refusal where
  /-- An axis is empty or not strictly ascending. -/
  | axes
  /-- The rows stop matching the grid at this position. -/
  | coverage (row : Nat)
  /-- A passing box needs a passing center. -/
  | outcome (p : Setting)
  deriving DecidableEq

structure Report where
  center : Answer
  box : Answer
  checked : Nat
  total : Nat
  deriving DecidableEq

/-- The rows, then the next grid setting as unknown if the scan stopped early. -/
def entries (axes : Axes) (rows : List Row) (f : Row → Outcome) : List Item :=
  rows.map (fun r => (r.point, f r)) ++
    ((firsts (rows.length + 1) axes).drop rows.length).map (·, .unresolved none)

def check (o : Objective) (axes : Axes) (rows : List Row) : Except Refusal Report :=
  if Ordered axes then
    let found := rows.map (·.point)
    let expected := firsts rows.length axes
    if found = expected then
      match rows.find? (!·.coherent) with
      | some r => .error (.outcome r.point)
      | none => .ok ⟨select o (entries axes rows Row.center),
          select o (entries axes rows Row.boxOutcome), rows.length, size axes⟩
    else .error (.coverage ((found.zip expected).takeWhile fun x => x.1 = x.2).length)
  else .error .axes

theorem entries_cover {axes rows} (f : Row → Outcome)
    (scan : rows.map (·.point) = firsts rows.length axes) :
    (∀ i ∈ entries axes rows f, OnGrid axes i.1) ∧ Covers axes (entries axes rows f) ∧
      (rows.length < size axes → ∃ r, (r, .unresolved none) ∈ entries axes rows f) := by
  rw [firsts_eq] at scan
  have blank (h : rows.length < size axes) :
      ∃ r, (r, .unresolved none) ∈ entries axes rows f := by
    rw [← size_eq] at h
    refine ⟨(grid axes)[rows.length], List.mem_append_right _ (List.mem_map.mpr ⟨_, ?_, rfl⟩)⟩
    simp [firsts_eq, List.drop_take, List.take_one, h]
  refine ⟨fun i hi => mem_grid.mp ?_, ?_, blank⟩
  · rcases List.mem_append.mp hi with h | h <;> obtain ⟨r, hr, rfl⟩ := List.mem_map.mp h
    · exact List.mem_of_mem_take (scan ▸ List.mem_map_of_mem hr)
    · rw [firsts_eq] at hr
      exact List.mem_of_mem_take (List.mem_of_mem_drop hr)
  · by_cases h : rows.length < size axes
    · exact .inr (blank h)
    · rw [List.take_of_length_le (by rw [size_eq]; omega)] at scan
      refine .inl fun q hq => ?_
      obtain ⟨r, hr, rfl⟩ := List.mem_map.mp (scan ▸ mem_grid.mpr hq)
      exact ⟨_, List.mem_append_left _ (List.mem_map_of_mem hr)⟩

private theorem box_holds {t : Truth} {r : Row} (h : r.Holds t) :
    r.boxOutcome.Holds t.box t.score r.point := by
  obtain ⟨p, c, b⟩ := r
  obtain ⟨hc, hp, hf⟩ := h
  cases c <;> cases b <;> first
    | exact hf rfl
    | exact hc
    | exact ⟨hp rfl, hc.2⟩
    | exact fun h => hc (t.inside _ h)
    | exact fun _ e => Option.some.inj e ▸ hc.2

/-- Both answers hold in every world that agrees with the supplied outcomes. -/
theorem check_sound (t : Truth) {o axes rows rep} (ok : check o axes rows = .ok rep)
    (holds : ∀ r ∈ rows, r.Holds t) :
    rep.center.Means o axes t.center t.score (entries axes rows Row.center) ∧
    rep.box.Means o axes t.box t.score (entries axes rows Row.boxOutcome) ∧
    rep.checked = rows.length ∧ rep.total = (grid axes).length := by
  simp only [check] at ok
  split at ok <;> try contradiction
  split at ok <;> try contradiction
  rename_i scan
  split at ok <;> cases ok
  have each (f : Row → Outcome) {good : Setting → Prop}
      (h : ∀ r ∈ rows, (f r).Holds good t.score r.point) :
      ∀ i ∈ entries axes rows f, i.2.Holds good t.score i.1 := by
    intro i hi
    rcases List.mem_append.mp hi with m | m <;> obtain ⟨r, hr, rfl⟩ := List.mem_map.mp m
    · exact h r hr
    · exact fun _ e => nomatch e
  have a := entries_cover Row.center scan
  have b := entries_cover Row.boxOutcome scan
  refine ⟨select_sound o (each _ fun r hr => (holds r hr).1) a.1 a.2.1,
    select_sound o (each _ fun r hr => box_holds (holds r hr)) b.1 b.2.1, rfl, (size_eq _).symm⟩

end Spike.Grid
