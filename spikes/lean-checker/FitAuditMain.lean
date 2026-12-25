import FitBounds
import StudyInput

open Std Lean.Grind
namespace Spike.Linear

/-- The largest factor error the application accepts. The bounds are proved for every error below
one, so this limit only separates `verified` from `over-limit`. No input can change it. -/
def fitLimit : Rat := 1 / 10^8

structure FitRequest where
  n : Nat
  p : Nat
  X : Mat n p Rat
  U : Mat p p Rat
  y : Vec n Rat
  b : Vec p Rat
  claim : Rat
  residual : Interval
  queries : List (Query p)

/-- Reads `fit-check-v1 n p`, the rows of `X`, the rows of `U`, the response, the stored
coefficients, the claimed factor error, the two ends for the residual sum of squares, the number of
queries, and for each query its row and two ends. Any further token makes the input malformed. -/
def fitRequest : Read FitRequest := do
  guard ((← word) = "fit-check-v1")
  let n ← count
  let p ← count
  let X ← vec n (vec p rat)
  let U ← vec p (vec p rat)
  let y ← vec n rat
  let b ← vec p rat
  let claim ← rat
  let residual ← interval
  let queries ← (List.range (← count)).mapM fun _ => do return ⟨← vec p rat, ← interval⟩
  return ⟨n, p, X, U, y, b, claim, residual, queries⟩

/-- What the checker computes from the matrices and the stored fit, whatever the request claims. -/
structure Computed where
  error : Rat
  residual : Rat
  energy : Rat

/-- `error = ‖Uᵀ(XᵀX)U − I‖∞`, `residual = ‖y − Xb‖²` and `energy = ‖UᵀXᵀ(y − Xb)‖²`, exactly. -/
def Computed.Exact (x : Computed) (r : FitRequest) : Prop :=
  let g := gradient r.X r.y r.b
  x.error = rowNorm (defect r.X r.U) ∧ x.residual = rss r.X r.y r.b ∧
    x.energy = factorCovariance r.U g g

/-- `understated` and `unbounded` refute the claimed factor error. The two `unproved` answers say
that the factor passed and the claimed ends are too narrow for this bound, not that they are false. -/
inductive FitAnswer where
  | verified (x : Computed)
  | overLimit (x : Computed)
  | understated (x : Computed)
  | unbounded (x : Computed)
  | unprovedResidual (x : Computed)
  | unprovedQueries (x : Computed) (which : List Nat)
  | malformed

def failing (ok : α → Bool) : Nat → List α → List Nat
  | _, [] => []
  | i, a :: rest => if ok a then failing ok (i+1) rest else i :: failing ok (i+1) rest

theorem mem_failing (ok : α → Bool) (l : List α) (i j : Nat) :
    i + j ∈ failing ok i l ↔ ∃ a, l[j]? = some a ∧ ok a = false := by
  have later (l : List α) : ∀ i, ∀ m ∈ failing ok i l, i ≤ m := by
    induction l with
    | nil => simp [failing]
    | cons a l ih =>
      intro i m h
      have := ih (i+1) m
      simp only [failing] at h
      split at h
      · have := this h; omega
      · rcases List.mem_cons.mp h with rfl | h
        · exact Nat.le_refl _
        · have := this h; omega
  induction l generalizing i j with
  | nil => simp [failing]
  | cons a l ih =>
    have out : i ∉ failing ok (i+1) l := fun h => by have := later l _ _ h; omega
    cases j with
    | zero => cases h : ok a <;> simp [failing, h, out]
    | succ j =>
      have step := ih (i+1) j
      rw [show i + 1 + j = i + (j+1) by omega] at step
      cases h : ok a <;> simp [failing, h, step]

theorem failing_nil (ok : α → Bool) (l : List α) : failing ok 0 l = [] ↔ l.all ok := by
  suffices ∀ i, failing ok i l = [] ↔ l.all ok from this 0
  induction l with
  | nil => simp [failing]
  | cons a l ih =>
    intro i
    cases h : ok a <;> simp [failing, h, ih]

section Judge
variable {p : Nat} (U : Mat p p Rat) (b : Vec p Rat) (k s v : Rat) (w : Vector Rat p)

def residualOk (S : Interval) : Bool :=
  decide ((S.lo ≤ 0 ∨ v ≤ (1-k)*(s - S.lo)) ∧ (1+k)*(s - S.hi) ≤ v)

def queryOk (a : Query p) : Bool :=
  let z := Vector.ofFn (mv (tr U) a.q)
  encloses a.value (dot a.q b + dot (fun j : Fin p => z[j]) fun j : Fin p => w[j]) (1-k)
    (k*k*(dot (fun j : Fin p => z[j]) (fun j : Fin p => z[j]) * v))

end Judge

/-- Decides `fitCheck` once per request and names the first part that is not proved. -/
def judgeFit (r : FitRequest) : FitAnswer :=
  let (s, w) := reduced r.X r.U r.y r.b
  let v := dot (fun j : Fin r.p => w[j]) fun j : Fin r.p => w[j]
  let error := covarianceError r.X r.U
  let x : Computed := ⟨error, s, v⟩
  if r.claim < error then .understated x
  else if 1 ≤ r.claim then .unbounded x
  else if residualOk r.claim s v r.residual then
    match failing (queryOk r.U r.b r.claim v w) 0 r.queries with
    | [] => if fitLimit < r.claim then .overLimit x else .verified x
    | which => .unprovedQueries x which
  else .unprovedResidual x

def auditFit (raw : String) : FitAnswer :=
  match parse fitRequest (tokens raw) with
  | some r => judgeFit r
  | none => .malformed

def FitRequest.Accepted (r : FitRequest) : Prop :=
  fitCheck r.X r.U r.y r.b r.claim r.residual r.queries = true

/-- What each answer says about a parsed request. -/
def FitAnswer.About (a : FitAnswer) (r : FitRequest) : Prop :=
  let part (Q : List (Query r.p)) := fitCheck r.X r.U r.y r.b r.claim r.residual Q
  match a with
  | .verified x => x.Exact r ∧ r.Accepted ∧ r.claim ≤ fitLimit
  | .overLimit x => x.Exact r ∧ r.Accepted ∧ fitLimit < r.claim
  | .understated x => x.Exact r ∧ r.claim < x.error
  | .unbounded x => x.Exact r ∧ x.error ≤ r.claim ∧ 1 ≤ r.claim
  | .unprovedResidual x => x.Exact r ∧ covarianceCheck r.X r.U r.claim ∧ part [] = false
  | .unprovedQueries x which => x.Exact r ∧ part [] ∧ which ≠ [] ∧
      ∀ j, j ∈ which ↔ ∃ a, r.queries[j]? = some a ∧ part [a] = false
  | .malformed => False

theorem judgeFit_about (r : FitRequest) : (judgeFit r).About r := by
  let s := (reduced r.X r.U r.y r.b).1
  let w := (reduced r.X r.U r.y r.b).2
  let v := dot (fun j : Fin r.p => w[j]) fun j : Fin r.p => w[j]
  have split (Q : List (Query r.p)) : fitCheck r.X r.U r.y r.b r.claim r.residual Q =
      (covarianceCheck r.X r.U r.claim && residualOk r.claim s v r.residual &&
        Q.all (queryOk r.U r.b r.claim v w)) := rfl
  have exact_values : Computed.Exact ⟨covarianceError r.X r.U, s, v⟩ r := by
    refine ⟨covarianceError_eq _ _, ?_, ?_⟩ <;> simp [s, v, w, reduced_eq, factorCovariance]
  change FitAnswer.About (if r.claim < covarianceError r.X r.U then _ else _) r
  split
  · exact ⟨exact_values, by assumption⟩
  rename_i covers
  split
  · exact ⟨exact_values, Rat.not_lt.mp covers, by assumption⟩
  rename_i small
  have cov : covarianceCheck r.X r.U r.claim = true := by
    simpa [covarianceCheck] using ⟨Rat.not_lt.mp covers, Rat.not_le.mp small⟩
  split
  · rename_i res
    change residualOk r.claim s v r.residual = true at res
    split
    · rename_i none
      have all := (failing_nil _ _).mp none
      have ok : r.Accepted := (split _).trans (by rw [cov, res]; exact all)
      split
      · exact ⟨exact_values, ok, by assumption⟩
      · exact ⟨exact_values, ok, Rat.not_lt.mp (by assumption)⟩
    · rename_i some
      refine ⟨exact_values, by simp [split, cov, res], some, fun j => ?_⟩
      have := mem_failing (queryOk r.U r.b r.claim v w) r.queries 0 j
      rw [Nat.zero_add] at this
      refine this.trans (exists_congr fun a => and_congr_right fun _ => ?_)
      change _ ↔ fitCheck _ _ _ _ _ _ [a] = false
      rw [split, cov, res]
      simp
  · rename_i res
    refine ⟨exact_values, cov, ?_⟩
    change ¬ residualOk r.claim s v r.residual = true at res
    simp [split, res]

theorem auditFit_about (raw : String) :
    match parse fitRequest (tokens raw) with
    | some r => (auditFit raw).About r
    | none => auditFit raw = .malformed := by
  cases h : parse fitRequest (tokens raw) <;> simp only [auditFit, h]
  exact judgeFit_about _

def FitAnswer.word : FitAnswer → String
  | .verified _ => "verified"
  | .overLimit _ => "over-limit"
  | .understated _ => "understated"
  | .unbounded _ => "unbounded"
  | .unprovedResidual _ => "unproved-rss"
  | .unprovedQueries .. => "unproved-queries"
  | .malformed => "malformed"

/-- The word, then the three computed numbers, then the positions of the unproved queries. -/
def FitAnswer.line (a : FitAnswer) : String :=
  match a with
  | .verified x | .overLimit x | .understated x | .unbounded x | .unprovedResidual x =>
    s!"{a.word} {x.error} {x.residual} {x.energy}"
  | .unprovedQueries x which =>
    which.foldl (fun line j => s!"{line} {j}") s!"{a.word} {x.error} {x.residual} {x.energy}"
  | .malformed => a.word

/-- Exit status 1 is left to Lean, which uses it when the program itself fails. -/
def FitAnswer.code : FitAnswer → UInt32
  | .verified _ => 0
  | .overLimit _ => 2
  | .understated _ => 3
  | .unbounded _ => 4
  | .unprovedResidual _ => 5
  | .unprovedQueries .. => 6
  | .malformed => 7

section Meaning
variable {R : Type} [CommRing R] [LE R] [LT R] (e : Embedding R)

/-- The least-squares problem of the request has exactly one solution. It is rational, its residual
sum of squares lies between the claimed ends, and so does its value at every query. -/
def Certified (r : FitRequest) : Prop :=
  ∃ s : Vec r.p Rat, LeastSquares r.X r.y s ∧ ∀ c : Vec r.p R,
    let A := liftM e.cast r.X
    let Y := liftV e.cast r.y
    (LeastSquares A Y c ↔ c = liftV e.cast s) ∧
    (LeastSquares A Y c →
      (e.cast r.residual.lo ≤ rss A Y c ∧ rss A Y c ≤ e.cast r.residual.hi) ∧
      ∀ a ∈ r.queries, let x := dot (liftV e.cast a.q) c
        e.cast a.value.lo ≤ x ∧ x ≤ e.cast a.value.hi)

variable [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

theorem certified_of_accepted {r : FitRequest} (ok : r.Accepted) : Certified e r := by
  obtain ⟨s, best, moves⟩ := covarianceCheck_solution e ((fitCheck_iff ..).mp ok).1 r.y
  have still : (fun i => liftV e.cast r.y i + mv (liftM e.cast r.X) (fun _ => 0) i) =
      liftV e.cast r.y := by
    funext i
    rw [show mv (liftM e.cast r.X) (fun _ => 0) i = 0 from (dot_comm _ _).trans (dot_zero _)]
    grind
  refine ⟨s, best, fun c => ⟨?_, fun h => ?_⟩⟩
  · have := moves (fun _ => 0) c
    rw [still] at this
    rw [this, show diff c (fun _ => 0) = c by funext i; simp only [diff]; grind]
  · have := fitCheck_sound e ok (fun _ => 0) (c := c)
    simp only [still] at this
    obtain ⟨residual, query⟩ := this h
    refine ⟨residual, fun a ha => ?_⟩
    have := query a ha
    simp only [(dot_comm (liftV e.cast a.q) fun _ => 0).trans (dot_zero _)] at this
    grind

/-- **What `verified` and `over-limit` prove.** The input parsed, the printed numbers are exact, and
every claimed end holds for the exact solution. `verified` also means that the claimed factor error
is within the limit of the application. -/
theorem auditFit_sound (raw : String)
    (ok : (auditFit raw).word = "verified" ∨ (auditFit raw).word = "over-limit") :
    ∃ r x, parse fitRequest (tokens raw) = some r ∧ x.Exact r ∧
      (auditFit raw = .verified x ∧ r.claim ≤ 1 / 10^8 ∨
        auditFit raw = .overLimit x ∧ 1 / 10^8 < r.claim) ∧
      x.error ≤ r.claim ∧ r.claim < 1 ∧ r.Accepted ∧ Certified e r := by
  have about := auditFit_about raw
  split at about
  · rename_i r parsed
    have factor (ok : r.Accepted) := (covarianceCheck_iff ..).mp ((fitCheck_iff ..).mp ok).1
    generalize auditFit raw = a at *
    cases a <;> simp [FitAnswer.word] at ok
    · obtain ⟨same, good, limit⟩ := about
      exact ⟨r, _, parsed, same, .inl ⟨rfl, limit⟩, same.1 ▸ (factor good).1, (factor good).2, good,
        certified_of_accepted e good⟩
    · obtain ⟨same, good, limit⟩ := about
      exact ⟨r, _, parsed, same, .inr ⟨rfl, limit⟩, same.1 ▸ (factor good).1, (factor good).2, good,
        certified_of_accepted e good⟩
  · simp [about, FitAnswer.word] at ok

/-- Exit status 0 is the word `verified`, so an error over the limit never passes as verified. -/
theorem code_zero_iff (a : FitAnswer) : a.code = 0 ↔ a.word = "verified" := by
  cases a <;> simp [FitAnswer.word, FitAnswer.code]

end Meaning
end Spike.Linear

/-- Prints one line for each file. The exit status is 0 only when every file is verified, and is
otherwise the largest status among the files. -/
def main (args : List String) : IO UInt32 := do
  if args.isEmpty then throw (IO.userError "expected fit check files")
  let mut code := 0
  for path in args do
    let answer := Spike.Linear.auditFit (← IO.FS.readFile path)
    IO.println answer.line
    code := max code answer.code
  return code
