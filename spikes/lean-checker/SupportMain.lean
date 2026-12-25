import StableSupport
import StudyInput

open Std Lean.Grind
namespace Spike.Linear

/-- The largest claimed factor error a decision may use, equal to the limit in `CovarianceMain`.
No input can change it. -/
def supportClaimLimit : Rat := 1 / 10^8

structure SupportRequest where
  n : Nat
  p : Nat
  X : Mat n p Rat
  U : Mat p p Rat
  claim : Rat
  slack : Rat
  q : Vec p Rat
  nonneg : 0 ≤ slack

/-- Reads `support-check-v1 n p`, the rows of `X`, the rows of `U`, the claimed factor error, the
relative slack and the query row. A negative slack is malformed, and so is any further token. -/
def supportRequest : Read SupportRequest := do
  guard ((← word) = "support-check-v1")
  let n ← count
  let p ← count
  let X ← vec n (vec p rat)
  let U ← vec p (vec p rat)
  let claim ← rat
  let slack ← rat
  let q ← vec p rat
  if h : 0 ≤ slack then return ⟨n, p, X, U, claim, slack, q, h⟩ else failure

/-- `support` recomputes the factor error and refuses a claim below it. -/
def judgeSupport (r : SupportRequest) : Support :=
  if r.claim ≤ supportClaimLimit then support r.X r.U r.claim r.slack (.exact r.X r.U r.q)
  else .unresolved

/-- `none` means the input is malformed. -/
def checkSupport (raw : String) : Option Support :=
  (parse supportRequest (tokens raw)).map judgeSupport

def supportLine : Option Support → String
  | some .within => "within"
  | some .beyond => "beyond"
  | some .unresolved => "unresolved"
  | none => "malformed"

/-- Exit status 1 is left to Lean, which uses it when the program itself fails. -/
def supportStatus (answers : List (Option Support)) : UInt32 :=
  if none ∈ answers then 2 else 0

theorem supportLine_iff (a : Option Support) :
    (supportLine a = "within" ↔ a = some .within) ∧ (supportLine a = "beyond" ↔ a = some .beyond) ∧
    (supportLine a = "unresolved" ↔ a = some .unresolved) ∧ (supportLine a = "malformed" ↔ a = none) := by
  rcases a with _ | _ | _ | _ <;> simp [supportLine]

theorem supportStatus_iff (answers : List (Option Support)) :
    (supportStatus answers = 0 ↔ none ∉ answers) ∧ (supportStatus answers = 2 ↔ none ∈ answers) := by
  unfold supportStatus
  split <;> simp_all

theorem malformed_iff (raw : String) :
    supportLine (checkSupport raw) = "malformed" ↔ parse supportRequest (tokens raw) = none := by
  rw [(supportLine_iff _).2.2.2, checkSupport, Option.map_eq_none_iff]

/-! ### What the parser guarantees -/

/-- Every value a reader returns satisfies `P`. -/
private def Yields (read : Read α) (P : α → Prop) : Prop :=
  ∀ ts a rest, read ts = some (a, rest) → P a

private theorem Yields.bind {m : Read α} {f : α → Read β} {P : α → Prop} {Q : β → Prop}
    (h : Yields m P) (g : ∀ a, P a → Yields (f a) Q) : Yields (m >>= f) Q := by
  intro ts b rest run
  obtain ⟨⟨a, mid⟩, first, second⟩ := Option.bind_eq_some_iff.mp run
  exact g a (h _ _ _ first) _ _ _ second

/-- Tokens after the ones a reader takes do not affect it. -/
private def Local (read : Read α) : Prop :=
  ∀ ts a rest, read ts = some (a, rest) → ∀ extra, read (ts ++ extra) = some (a, rest ++ extra)

private theorem Local.bind {m : Read α} {f : α → Read β} (h : Local m) (g : ∀ a, Local (f a)) :
    Local (m >>= f) := by
  intro ts b rest run extra
  obtain ⟨⟨a, mid⟩, first, second⟩ := Option.bind_eq_some_iff.mp run
  exact Option.bind_eq_some_iff.mpr ⟨(a, mid ++ extra), h _ _ _ first extra, g a _ _ _ second extra⟩

private theorem Local.pure (a : α) : Local (pure a : Read α) := by
  intro ts b rest run extra
  cases run
  rfl

private theorem Local.failure : Local (failure : Read α) := nofun

private theorem Local.lift (o : Option α) : Local (StateT.lift o : Read α) := by
  intro ts a rest run extra
  cases o with
  | none => cases run
  | some b => cases run; rfl

private theorem Local.guard (c : Prop) [Decidable c] : Local (guard c : Read Unit) := by
  unfold _root_.guard
  split
  · exact .pure _
  · exact .failure

private theorem word_local : Local word := by
  intro ts a rest run extra
  cases ts with
  | nil => cases run
  | cons s ts => cases run; rfl

private theorem rat_local : Local rat := .bind word_local fun _ => .lift _

private theorem count_run {ts rest : List String} {n : Nat} :
    count ts = some (n, rest) ↔ ∃ w, ts = w :: rest ∧ w.toNat? = some n ∧ 0 < n ∧ n ≤ rest.length := by
  cases ts with
  | nil => exact ⟨nofun, fun ⟨_, h, _⟩ => nomatch h⟩
  | cons w ts =>
    change (w.toNat?.bind fun a => some (a, ts)).bind (fun x =>
      ((guard (0 < x.1 ∧ x.1 ≤ x.2.length) : Read Unit) x.2).bind fun y => some (x.1, y.2)) = _ ↔ _
    cases h : w.toNat? with
    | none => simp [h]
    | some m =>
      by_cases c : 0 < m ∧ m ≤ ts.length
      · have : (guard (0 < m ∧ m ≤ ts.length) : Read Unit) ts = some ((), ts) := by
          simp only [guard, ite_eq_left c]; rfl
        simp only [Option.bind_some, this]
        grind
      · have : (guard (0 < m ∧ m ≤ ts.length) : Read Unit) ts = none := by
          simp only [guard, ite_eq_right c]; rfl
        simp only [Option.bind_some, this]
        grind

private theorem count_local : Local count := by
  intro ts n rest run extra
  obtain ⟨w, rfl, h, pos, le⟩ := count_run.mp run
  exact count_run.mpr ⟨w, rfl, h, pos, by rw [List.length_append]; omega⟩

private theorem vec_local {read : Read α} (h : Local read) (n : Nat) : Local (vec n read) := by
  have all (l : List Nat) : Local (l.mapM fun _ => read) := by
    induction l with
    | nil => rw [List.mapM_nil]; exact .pure _
    | cons _ l ih =>
      rw [List.mapM_cons]
      exact .bind h fun _ => .bind ih fun _ => .pure _
  refine .bind (all _) fun xs => ?_
  dsimp only
  split
  · exact .pure _
  · exact .failure

private theorem supportRequest_local : Local supportRequest := by
  refine .bind word_local fun _ => .bind (.guard _) fun _ => .bind count_local fun n =>
    .bind count_local fun p => .bind (vec_local (vec_local rat_local p) n) fun _ =>
    .bind (vec_local (vec_local rat_local p) p) fun _ => .bind rat_local fun _ =>
    .bind rat_local fun _ => .bind (vec_local rat_local p) fun _ => ?_
  split
  · exact .pure _
  · exact .failure

private theorem parse_run {read : Read α} {ts : List String} {a : α} :
    parse read ts = some a ↔ read ts = some (a, []) := by
  change (read ts).bind _ = _ ↔ _
  rcases read ts with _ | ⟨b, _ | ⟨w, rest⟩⟩ <;> simp <;> rfl

/-- **No supplied verdict.** Adding tokens after a well-formed input, such as an expected answer or a
limit, always makes it malformed. -/
theorem supportRequest_no_extra {ts extra : List String} {r : SupportRequest}
    (ok : parse supportRequest ts = some r) (more : extra ≠ []) :
    parse supportRequest (ts ++ extra) = none := by
  have run := supportRequest_local _ _ _ (parse_run.mp ok) extra
  refine Option.eq_none_iff_forall_ne_some.mpr fun a other => more ?_
  have := (parse_run.mp other).symm.trans run
  simp only [List.nil_append, Option.some.injEq, Prod.mk.injEq] at this
  exact this.2.symm

theorem supportRequest_rows {ts : List String} {r : SupportRequest}
    (ok : parse supportRequest ts = some r) : 0 < r.n := by
  have any {α} (m : Read α) : Yields m fun _ => True := fun _ _ _ _ => trivial
  suffices rows : Yields supportRequest fun r => 0 < r.n from rows _ _ _ (parse_run.mp ok)
  refine .bind (any _) fun _ _ => .bind (any _) fun _ _ =>
    .bind (P := (0 < ·)) (fun _ _ _ run => ?_) fun n pos => .bind (any _) fun _ _ =>
    .bind (any _) fun _ _ => .bind (any _) fun _ _ => .bind (any _) fun _ _ => .bind (any _) fun _ _ =>
    .bind (any _) fun _ _ => ?_
  · obtain ⟨_, _, _, pos, _⟩ := count_run.mp run
    exact pos
  · intro ts r rest run
    split at run
    · cases run; exact pos
    · cases run

/-! ### What each answer proves -/

section
variable {R : Type} [CommRing R] [LE R] [LT R] (e : Embedding R)

/-- `m` is the largest exact leverage of a training row: one row attains it and none exceeds it. -/
def IsMaxLeverage {n p : Nat} (X : Mat n p Rat) (B : Mat p p R) (m : R) : Prop :=
  (∃ i, m = leverage B (liftM e.cast X i)) ∧ ∀ i, leverage B (liftM e.cast X i) ≤ m

/-- The design has an exact inverse `B = (XᵀX)⁻¹`. For every such `B` in the extension, the exact
leverage of the query and `1 + slack` times the largest training leverage satisfy `relation`. -/
def SupportRequest.Compares (r : SupportRequest) (relation : R → R → Prop) : Prop :=
  (∃ B : Mat r.p r.p Rat, RightInverse (liftM e.cast r.X) (liftM e.cast B)) ∧
  ∀ B : Mat r.p r.p R, RightInverse (liftM e.cast r.X) B →
    ∃ m, IsMaxLeverage e r.X B m ∧ relation (leverage B (liftV e.cast r.q)) ((1 + e.cast r.slack) * m)

variable [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

omit [LT R] [LawfulOrderLT R] [OrderedRing R] in
private theorem largest_reached [DecidableLE R] {n : Nat} (f : Vec n R) (some : 0 < n)
    (h : ∀ i, 0 ≤ f i) : ∃ i, largest f = f i := by
  induction n with
  | zero => exact absurd some (Nat.lt_irrefl 0)
  | succ n ih =>
    simp only [largest]
    split
    · rename_i le
      cases n with
      | zero => exact ⟨0, le_antisymm (h 0) le⟩
      | succ n =>
        obtain ⟨i, hi⟩ := ih (fun i => f i.succ) (Nat.succ_pos n) fun i => h i.succ
        exact ⟨i.succ, hi⟩
    · exact ⟨0, rfl⟩

theorem maxLeverage_isMax [DecidableLE R] {n p : Nat} {X : Mat n p Rat} {B : Mat p p R}
    (rows : 0 < n) (inv : RightInverse (liftM e.cast X) B) :
    IsMaxLeverage e X B (maxLeverage e X B) := by
  refine ⟨largest_reached _ rows fun i => ?_, (largest_le_iff _ (largest_nonneg _)).mp (le_refl _)⟩
  rw [leverage_identity inv]
  exact (squares _).1

/-- **What `within` and `beyond` prove.** The input parsed, the claim covers the exact factor error
`‖Uᵀ(XᵀX)U − I‖∞` and is at most `1/10⁸`, and the printed word states the exact comparison of the
query leverage with the largest training leverage in every ordered extension of the rationals. -/
theorem checkSupport_sound (raw : String) :
    (supportLine (checkSupport raw) = "within" → ∃ r, parse supportRequest (tokens raw) = some r ∧
      rowNorm (defect r.X r.U) ≤ r.claim ∧ r.claim ≤ 1 / 10^8 ∧ r.Compares e (· ≤ ·)) ∧
    (supportLine (checkSupport raw) = "beyond" → ∃ r, parse supportRequest (tokens raw) = some r ∧
      rowNorm (defect r.X r.U) ≤ r.claim ∧ r.claim ≤ 1 / 10^8 ∧ r.Compares e (fun q m => m < q)) := by
  classical
  have decided (r : SupportRequest) (ok : judgeSupport r ≠ .unresolved) :
      r.claim ≤ supportClaimLimit ∧ covarianceCheck r.X r.U r.claim ∧
        judgeSupport r = support r.X r.U r.claim r.slack (.exact r.X r.U r.q) := by
    unfold judgeSupport at ok ⊢
    split at ok
    · rename_i small
      refine ⟨small, Classical.byContradiction fun no => ok (by simp [support, no]), ite_eq_left small⟩
    · exact absurd rfl ok
  constructor
  · intro line
    obtain ⟨r, parsed, answer⟩ := Option.map_eq_some_iff.mp ((supportLine_iff _).1.mp line)
    obtain ⟨small, check, same⟩ := decided r (by rw [answer]; nofun)
    refine ⟨r, parsed, ((covarianceCheck_iff _ _ _).mp check).1, small,
      covarianceCheck_inverse e _ _ _ check, fun B inv =>
        ⟨_, maxLeverage_isMax e (supportRequest_rows parsed) inv, ?_⟩⟩
    exact (support_exact_sound e _ _ _ _ _ inv).1 (same ▸ answer)
  · intro line
    obtain ⟨r, parsed, answer⟩ := Option.map_eq_some_iff.mp ((supportLine_iff _).2.1.mp line)
    obtain ⟨small, check, same⟩ := decided r (by rw [answer]; nofun)
    refine ⟨r, parsed, ((covarianceCheck_iff _ _ _).mp check).1, small,
      covarianceCheck_inverse e _ _ _ check, fun B inv =>
        ⟨_, maxLeverage_isMax e (supportRequest_rows parsed) inv, ?_⟩⟩
    exact (support_exact_sound e _ _ _ _ _ inv).2 (same ▸ answer)

end

/-- **Tested rows are accepted.** When the claim covers the exact factor error and is within the
limit, a query equal to any training row prints `within`, including at zero slack. -/
theorem checkSupport_tested (raw : String) (r : SupportRequest)
    (parsed : parse supportRequest (tokens raw) = some r)
    (covers : rowNorm (defect r.X r.U) ≤ r.claim) (small : r.claim ≤ 1 / 10^8)
    (i : Fin r.n) (row : r.q = r.X i) : supportLine (checkSupport raw) = "within" := by
  have below : r.claim < 1 := Std.lt_of_le_of_lt small (by decide +kernel)
  rw [(supportLine_iff _).1, checkSupport, parsed, Option.map_some, judgeSupport]
  rw [ite_eq_left (show r.claim ≤ supportClaimLimit from small), row]
  exact congrArg some
    (support_tested _ _ _ _ ((covarianceCheck_iff _ _ _).mpr ⟨covers, below⟩) r.nonneg i)

end Spike.Linear

/-- Prints one line for each file. The exit status is 0 when every file is well formed, whatever the
decisions, and 2 when any file is malformed. -/
def main (args : List String) : IO UInt32 := do
  if args.isEmpty then throw (IO.userError "expected support check files")
  let mut answers := []
  for path in args do
    let answer := Spike.Linear.checkSupport (← IO.FS.readFile path)
    IO.println (Spike.Linear.supportLine answer)
    answers := answer :: answers
  return Spike.Linear.supportStatus answers
