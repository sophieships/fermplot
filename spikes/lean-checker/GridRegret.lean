import Grid

/-!
What a grid choice made on reported scores says about the exact scores.

`check` ranks reported scores. Here each exact score is known only to lie within `err q` of the
reported score. A proven choice then has bounded regret, and `separated` decides when it is the
one true best. The outcomes (`Row.Holds`) and the errors (`Near`) are hypotheses.
-/

open Std
namespace Spike.Grid

/-- How much better score `b` is than score `a`. Negative when it is worse. -/
def gain : Objective → Rat → Rat → Rat
  | .maximize, a, b => b - a
  | .minimize, a, b => a - b

theorem gain_neg {o a b} : gain o a b < 0 ↔ Better o a b := by
  cases o <;> simp only [gain, Better] <;> grind

section
variable (o : Objective) (axes : Axes) (ok : Setting → Prop) (reported exact err : Setting → Rat)

/-- Every eligible exact score lies within its own error of the reported score. -/
def Near : Prop :=
  ∀ q, OnGrid axes q → ok q → reported q - err q ≤ exact q ∧ exact q ≤ reported q + err q

/-- `p` is strictly better than every other eligible setting, so no tie rule is involved. -/
def Winner (p : Setting) : Prop :=
  OnGrid axes p ∧ ok p ∧ ∀ q, OnGrid axes q → ok q → q ≠ p → Better o (exact p) (exact q)

end

variable {o : Objective} {axes : Axes} {ok : Setting → Prop} {reported exact err : Setting → Rat}
  {p q : Setting} {v : Rat} {items : List Item}

theorem Winner.best (h : Winner o axes ok exact p) : Best o axes ok exact p :=
  ⟨h.1, h.2.1, fun q hq okq ne => .inl (h.2.2 q hq okq ne)⟩

/-- Any eligible setting that `p` does not strictly beat is `p`. -/
theorem Winner.unique (h : Winner o axes ok exact p) (hq : OnGrid axes q) (okq : ok q)
    (rival : ¬Better o (exact p) (exact q)) : q = p :=
  Classical.byContradiction fun ne => rival (h.2.2 q hq okq ne)

/-! ### Regret from the ranking alone -/

theorem gain_le (near : Near axes ok reported exact err) (hp : OnGrid axes p) (okp : ok p)
    (hq : OnGrid axes q) (okq : ok q) :
    gain o (exact p) (exact q) ≤ gain o (reported p) (reported q) + err p + err q := by
  have a := near p hp okp
  have b := near q hq okq
  cases o <;> simp only [gain] <;> grind

/-- No eligible setting is truly better than the reported best by more than the two errors. -/
theorem Best.regret (best : Best o axes ok reported p) (near : Near axes ok reported exact err)
    (hq : OnGrid axes q) (okq : ok q) : gain o (exact p) (exact q) ≤ err p + err q := by
  have a := gain_le (o := o) near best.1 best.2.1 hq okq
  have b : gain o (reported p) (reported q) ≤ 0 := by
    by_cases e : q = p
    · subst e; cases o <;> simp only [gain] <;> grind
    · have lead := best.2.2 q hq okq e
      cases o <;> simp only [Leads, Better, gain] at lead ⊢ <;> grind
  grind

/-! ### Certificate -/

def Outcome.known : Outcome → Option Rat
  | .pass v => some v
  | .fail => none
  | .unresolved s => s

/-- The most each other listed setting could gain over `p`, given the errors. -/
def reach (o : Objective) (err : Setting → Rat) (p : Setting) (v : Rat) (items : List Item) :
    List Rat :=
  items.filterMap fun i =>
    if i.1 = p then none else i.2.known.map fun w => gain o v w + err p + err i.1

/-- The largest entry, or zero when none is positive. -/
def worst (l : List Rat) : Rat := l.foldr (fun g r => if r < g then g else r) 0

/-- No other listed setting can reach the exact score of `p`. -/
def separated (o : Objective) (err : Setting → Rat) (p : Setting) (v : Rat) (items : List Item) :
    Bool :=
  (reach o err p v items).all (· < 0)

/-- For a proven choice, its regret bound and whether it is certainly the one true best. -/
def assess (o : Objective) (err : Setting → Rat) (items : List Item) : Answer → Option (Rat × Bool)
  | .best p v => some (worst (reach o err p v items), separated o err p v items)
  | _ => none

private theorem worst_nonneg (l : List Rat) : 0 ≤ worst l := by
  induction l with
  | nil => simp [worst]
  | cons x xs ih => simp only [worst, List.foldr_cons] at ih ⊢; split <;> grind

private theorem le_worst {l : List Rat} {g : Rat} (h : g ∈ l) : g ≤ worst l := by
  induction l with
  | nil => contradiction
  | cons x xs ih =>
    simp only [worst, List.foldr_cons] at ih ⊢
    rcases List.mem_cons.mp h with e | m
    · split <;> grind
    · have := ih m
      split <;> grind

private theorem reach_mem (holds : ∀ i ∈ items, i.2.Holds ok reported i.1)
    (cover : Covers axes items) (closed : ∀ r, (r, .unresolved none) ∉ items)
    (hq : OnGrid axes q) (okq : ok q) (ne : q ≠ p) :
    gain o v (reported q) + err p + err q ∈ reach o err p v items := by
  rcases cover with all | ⟨r, blank⟩
  · obtain ⟨x, hx⟩ := all q hq
    have hold := holds _ hx
    have known : x.known = some (reported q) := by
      rcases x with w | _ | _ | w
      · exact congrArg some hold.2.symm
      · exact absurd okq hold
      · exact absurd hx (closed q)
      · exact congrArg some (hold w rfl).symm
    exact List.mem_filterMap.mpr ⟨_, hx, by simp [ne, known]⟩
  · exact absurd blank (closed r)

/-- What the errors allow for a proven choice `p` among settings that satisfy `ok`. -/
structure Certified (o : Objective) (axes : Axes) (ok : Setting → Prop)
    (reported exact err : Setting → Rat) (items : List Item) (p : Setting) (v : Rat) : Prop where
  best : Best o axes ok reported p
  value : reported p = v
  /-- The two errors bound the regret. -/
  regret : ∀ q, OnGrid axes q → ok q → gain o (exact p) (exact q) ≤ err p + err q
  /-- So does the computed bound. -/
  computed : ∀ q, OnGrid axes q → ok q →
    gain o (exact p) (exact q) ≤ worst (reach o err p v items)
  winner : separated o err p v items = true → Winner o axes ok exact p

theorem certified (means : (Answer.best p v).Means o axes ok reported items)
    (holds : ∀ i ∈ items, i.2.Holds ok reported i.1) (cover : Covers axes items)
    (near : Near axes ok reported exact err) :
    Certified o axes ok reported exact err items p v := by
  obtain ⟨best, rfl, closed⟩ := means
  refine ⟨best, rfl, fun q => best.regret near, fun q hq okq => ?_,
    fun sep => ⟨best.1, best.2.1, fun q hq okq ne => gain_neg.mp ?_⟩⟩
  · by_cases e : q = p
    · subst e
      have := worst_nonneg (reach o err q (reported q) items)
      cases o <;> simp only [gain] <;> grind
    · have a := gain_le (o := o) near best.1 best.2.1 hq okq
      have b := le_worst (reach_mem (o := o) (err := err) (v := reported p) holds cover closed hq okq e)
      grind
  · have a := gain_le (o := o) near best.1 best.2.1 hq okq
    have b := List.all_eq_true.mp sep _ (reach_mem holds cover closed hq okq ne)
    simp only [decide_eq_true_eq] at b
    grind

/-! ### From an accepted scan -/

private theorem listed {good : Setting → Prop} {rows : List Row} (f : Row → Outcome)
    (h : ∀ r ∈ rows, (f r).Holds good reported r.point) :
    ∀ i ∈ entries axes rows f, i.2.Holds good reported i.1 := by
  intro i hi
  rcases List.mem_append.mp hi with m | m <;> obtain ⟨r, hr, rfl⟩ := List.mem_map.mp m
  · exact h r hr
  · exact fun _ e => nomatch e

private theorem box_outcome {t : Truth} {r : Row} (h : r.Holds t) :
    r.boxOutcome.Holds t.box t.score r.point := by
  obtain ⟨p, c, b⟩ := r
  obtain ⟨hc, hp, hf⟩ := h
  cases c <;> cases b <;> first
    | exact hf rfl
    | exact hc
    | exact ⟨hp rfl, hc.2⟩
    | exact fun h => hc (t.inside _ h)
    | exact fun _ e => Option.some.inj e ▸ hc.2

/-- Both choices of an accepted scan, read against exact scores. `t.score` is the reported score. -/
theorem check_certified (t : Truth) {rows rep} (run : check o axes rows = .ok rep)
    (holds : ∀ r ∈ rows, r.Holds t) :
    (∀ p v, rep.center = .best p v → Near axes t.center t.score exact err →
      Certified o axes t.center t.score exact err (entries axes rows Row.center) p v) ∧
    (∀ p v, rep.box = .best p v → Near axes t.box t.score exact err →
      Certified o axes t.box t.score exact err (entries axes rows Row.boxOutcome) p v) := by
  have sound := check_sound t run holds
  have scan : rows.map (·.point) = firsts rows.length axes := by
    simp only [check] at run
    split at run <;> try contradiction
    split at run <;> trivial
  exact ⟨fun p v e near => certified (e ▸ sound.1) (listed _ fun r hr => (holds r hr).1)
      (entries_cover Row.center scan).2.1 near,
    fun p v e near => certified (e ▸ sound.2.1) (listed _ fun r hr => box_outcome (holds r hr))
      (entries_cover Row.boxOutcome scan).2.1 near⟩

/-! ### Sharpness -/

/-- Exact scores that put `p` at the bad end of its range and `q` at the good end. -/
def adverse (o : Objective) (reported err : Setting → Rat) (p q r : Setting) : Rat :=
  let up := reported r + err r
  let down := reported r - err r
  if r = p then (match o with | .maximize => down | .minimize => up)
  else if r = q then (match o with | .maximize => up | .minimize => down)
  else reported r

/-- For any other setting `q`, some exact scores within the errors attain its entry in `reach`. -/
theorem reach_attained (pos : ∀ r, 0 ≤ err r) (ne : q ≠ p) :
    Near axes ok reported (adverse o reported err p q) err ∧
    gain o (adverse o reported err p q p) (adverse o reported err p q q) =
      gain o (reported p) (reported q) + err p + err q := by
  refine ⟨fun r _ _ => ?_, ?_⟩
  · have := pos r
    simp only [adverse]
    cases o <;> simp only <;> split <;> (try split) <;> grind
  · cases o <;> simp only [adverse, gain, ne, ite_true, ite_false] <;> grind

private theorem worst_mem (l : List Rat) : worst l = 0 ∨ worst l ∈ l := by
  induction l with
  | nil => exact .inl rfl
  | cons x xs ih =>
    simp only [worst, List.foldr_cons] at ih ⊢
    split
    · simp
    · exact ih.imp id (List.mem_cons_of_mem _)

/-- A positive computed bound is the true gain of some listed setting for some exact scores. -/
theorem worst_attained (holds : ∀ i ∈ items, i.2.Holds ok reported i.1) (hv : reported p = v)
    (pos : ∀ r, 0 ≤ err r) (some_reach : worst (reach o err p v items) ≠ 0) :
    ∃ q x exact, (q, x) ∈ items ∧ q ≠ p ∧ Near axes ok reported exact err ∧
      gain o (exact p) (exact q) = worst (reach o err p v items) := by
  obtain ⟨⟨q, x⟩, mem, h⟩ :=
    List.mem_filterMap.mp ((worst_mem (reach o err p v items)).resolve_left some_reach)
  by_cases ne : q = p
  · simp [ne] at h
  · simp only [ne, ite_false, Option.map_eq_some_iff] at h
    obtain ⟨w, hw, h⟩ := h
    have score : reported q = w := by
      have hold := holds _ mem
      rcases x with u | _ | s
      · exact hold.2.trans (Option.some.inj hw)
      · contradiction
      · exact hold w hw
    have ⟨near, attained⟩ := reach_attained (o := o) (axes := axes) (ok := ok)
      (reported := reported) pos ne
    exact ⟨q, x, _, mem, ne, near, by rw [attained, score, hv, h]⟩

/-- When an eligible rival can reach `p`, the errors cannot show that `p` is the one true best. -/
theorem separation_needed (pos : ∀ r, 0 ≤ err r) (ne : q ≠ p) (hq : OnGrid axes q) (okq : ok q)
    (overlap : 0 ≤ gain o (reported p) (reported q) + err p + err q) :
    ∃ exact, Near axes ok reported exact err ∧ ¬Winner o axes ok exact p := by
  have ⟨near, attained⟩ := reach_attained (o := o) (axes := axes) (ok := ok) (reported := reported)
    pos ne
  refine ⟨_, near, fun win => ?_⟩
  have := gain_neg.mpr (win.2.2 q hq okq ne)
  grind

end Spike.Grid
