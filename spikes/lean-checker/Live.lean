import BoxVerify
import Quantile
import Binary64
import Factorial

open Std Lean.Grind
namespace Spike.Linear.Live

structure Setting where
  factor : String
  unit : String
  value : Rat
  width : Rat
  deriving DecidableEq

structure Run where
  id : String
  unit : String
  group : Option String
  levels : Point Rat
  value : Rat

structure Source where
  revision : String
  response : String
  unit : String
  side : Side
  limit : Rat
  settings : Point Setting
  rows : List Run

private def setting : Read Setting := do
  let s : Setting := ⟨← word, ← word, ← rat, ← rat⟩
  guard (s.unit = "1" ∧ 0 ≤ s.width)
  return s

private def readRun : Read (String × Option Run) := do
  let id ← word
  let membership ← word
  if membership = "reference" then return (id, none)
  guard (membership = "home")
  let status ← word
  let role ← word
  let design ← word
  if status = "archived" ∨ role = "blank" ∨ design = "validation" then return (id, none)
  guard ((status = "completed" ∨ status = "draft" ∨ status = "running") ∧ (role = "treatment" ∨ role = "control"))
  guard (design = "factorial" ∨ design = "center_point")
  let unit ← word
  let group ← match ← word with
    | "independent" => pure none
    | "grouped" => do pure (some (← word))
    | _ => failure
  return (id, some ⟨id, unit, group, ← point, ← rat⟩)

def source : Read Source := do
  guard ((← word) = "experiment-v2")
  guard ((← word) = "exact-training-maximum")
  let revision ← word
  let response ← word
  let unit ← word
  guard ((← word) = "2")
  guard ((← rat) = 19/20)
  for expected in ["full_quadratic", "raw", "max:v1", "one-new"] do
    guard ((← word) = expected)
  let side ← match ← word with
    | "upper" => pure Side.upper
    | "lower" => pure Side.lower
    | _ => failure
  let limit ← rat
  let axes : Point Setting := ⟨← setting, ← setting, ← setting⟩
  guard [axes.a.factor, axes.b.factor, axes.c.factor].Nodup
  let all ← (List.range (← count)).mapM fun _ => readRun
  guard (all.map Prod.fst).Nodup
  let rows := all.filterMap Prod.snd
  guard (rows.map Run.unit).Nodup
  return ⟨revision,response,unit,side,limit,axes,rows⟩

structure Batch where
  id : String
  members : List (String × Rat)
  levels : Point Rat
  mean : Rat

private def key (r : Run) : Bool × String := (r.group.isSome, r.group.getD r.unit)

def aggregate (rows : List Run) : Option (List Batch) := do
  let groups ← (rows.map key).eraseDups.mapM fun k => do
    let members := (rows.filter (fun r => key r == k)).mergeSort (fun a b => a.id ≤ b.id)
    let first :: rest := members | none
    guard (rest.all fun r => r.levels == first.levels)
    let id := rest.foldl (fun i r => min i r.unit) first.unit
    let sum := rest.foldl (fun v r => v + r.value) first.value
    return Batch.mk id (members.map fun r => (r.id,r.value)) first.levels (sum / members.length)
  return groups.mergeSort fun a b => a.id ≤ b.id

private def basis (rows : List Batch) (f : Point Rat → Rat) : Option Interval := do
  let a :: rest := rows | none
  let lo := rest.foldl (fun t r => min t (f r.levels)) (f a.levels)
  let hi := rest.foldl (fun t r => max t (f r.levels)) (f a.levels)
  guard (lo < hi)
  return ⟨(lo+hi)/2,(hi-lo)/2⟩

private def zip (f : α → β → γ) (u : Point α) (v : Point β) : Point γ :=
  ⟨f u.a v.a, f u.b v.b, f u.c v.c⟩

private def code (i : Interval) (x : Rat) := (x - i.lo) / i.hi

private def limits (i : Interval) (s : Setting) : Interval :=
  ⟨code i (s.value-s.width), code i (s.value+s.width)⟩

structure Derived where
  n : Nat
  study : Study n
  batches : Vec n Batch
  coding : Box
  center : Point Rat

def derive (s : Source) : Option Derived := do
  let rows ← aggregate s.rows
  let t ← quantile (rows.length-10)
  let spans : Box := ⟨← basis rows Point.a, ← basis rows Point.b, ← basis rows Point.c⟩
  let coding := (factorialBasis (rows.map Batch.levels)).getD spans
  let r := rows.get
  let study : Study rows.length :=
    ⟨s.revision, s.settings.map Setting.unit, s.unit, zip limits coding s.settings,
     some ⟨s.side,s.limit,t⟩, fun i => zip code coding (r i).levels, fun i => (r i).mean⟩
  return ⟨_, study, r, coding, zip code coding (s.settings.map Setting.value)⟩

structure ReportedRow where
  coded : Point Rat
  mean : Rat

structure Observed (n : Nat) where
  rows : Vec n ReportedRow
  codes : Point Rat
  center : String
  tolerance : String
  splits : Nat
  clean : Bool
  estimate : Rat
  displayed : Rat
  quantum : Rat

private def matchAxis (s : Setting) (coding : Interval) : Read Rat := do
  guard ((← word) = s.factor)
  guard ((← rat) = s.value)
  guard ((← interval) = coding)
  rat

private def matchRow (b : Batch) : Read ReportedRow := do
  guard ((← word) = b.id)
  guard ((← point) = b.levels)
  let members ← (List.range (← count)).mapM fun _ => word
  guard (members = b.members.map Prod.fst)
  return ⟨← point, ← rat⟩

def receipt (s : Source) (d : Derived) : Read (Observed d.n) := do
  guard ((← word) = s.revision)
  guard ((← word) = s.response)
  guard ((← word) = s.unit)
  guard ((← count) = d.n - 10)
  let codes : Point Rat := ⟨← matchAxis s.settings.a d.coding.a,
    ← matchAxis s.settings.b d.coding.b, ← matchAxis s.settings.c d.coding.c⟩
  let rows ← (List.finRange d.n).mapM fun i => matchRow (d.batches i)
  let center ← word
  let tolerance ← word
  let splits ← StateT.lift (← word).toNat?
  guard (splits ≤ 128)
  let clean ← word
  guard (clean = "1" ∨ clean = "0")
  if h : rows.length = d.n then
    return ⟨fun i => rows.get (i.cast h.symm), codes, center, tolerance, splits, clean == "1", ← rat, ← rat, ← rat⟩
  else failure

def codedRead (x y : Point Rat) : Bool :=
  nearest64 x.a y.a && nearest64 x.b y.b && nearest64 x.c y.c

def fitsRead (d : Derived) (o : Observed d.n) (i : Fin d.n) : Bool :=
  let x := d.study.points i
  let r := o.rows i
  codedRead x r.coded && reportedMean (d.study.y i) (d.batches i).members.length r.mean

-- Immediately below a power of ten the spacing is ten times finer.
def sameCell (v label q : Rat) : Bool :=
  decide (q ∈ ([1/1000000,1/100000,1/10000,1/1000,1/100,1/10,1,10,100,1000] : List Rat) ∧
    (label/q).den = 1 ∧ 1000*q ≤ label ∧ label < 10000*q ∧ 1/1000 ≤ v ∧ v < 1000000 ∧
    label-q/2 < v ∧ v < label+q/2 ∧ (label = 1000*q → label-q/20 < v))

theorem display_bound {a b label q : Rat} (ha : sameCell a label q) (hb : sameCell b label q) :
    a - b < q ∧ b - a < q := by
  simp only [sameCell, decide_eq_true_eq] at ha hb
  grind

structure Replay where
  input : Source
  data : Derived
  actual : Observed data.n
  proof : BoxProof

def decode (raw observed cert : String) : Option Replay := do
  let a := tokens raw
  let b := tokens cert
  guard (b.take a.length = a)
  let s ← parse source a
  let d ← derive s
  let o ← parse (receipt s d) (tokens observed)
  let c ← parse boxProof (b.drop a.length)
  return ⟨s,d,o,c⟩

def Replay.result (r : Replay) :=
  boxCheck r.data.study r.proof.model r.proof.exhibit

inductive Claim where
  | verified
  | grouped
  | fallback
  deriving DecidableEq

def independent (s : Source) : Bool :=
  s.rows.all fun r => r.group.isNone

def nontrivial (s : Source) : Prop :=
  0 < s.settings.a.width ∨ 0 < s.settings.b.width ∨ 0 < s.settings.c.width

instance (s : Source) : Decidable (nontrivial s) := by unfold nontrivial; infer_instance

def exhausted (s : Source) (o : Observed n) : Bool :=
  decide (o.tolerance = "budget_exhausted" ∧ o.splits = 128 ∧ nontrivial s)

def policy (s : Source) (o : Observed n) : Option Claim :=
  if o.tolerance = "pass" then some (if independent s then .verified else .grouped)
  else if exhausted s o ∧ independent s then some .fallback
  else none

def Replay.matches (r : Replay) : Bool :=
  let o := r.actual
  decide (o.center = "pass" ∧ o.clean ∧ codedRead r.data.center o.codes ∧
     (∀ i, fitsRead r.data o i) ∧ sameCell o.estimate o.displayed o.quantum ∧
     sameCell (dot (features r.data.center) r.proof.model.b) o.displayed o.quantum)

def Replay.claim (r : Replay) (out : Answer) : Option Claim :=
  if out = .accept ∧ r.matches then policy r.input r.actual else none

def Allowed (s : Source) (o : Observed n) : Claim → Prop
  | .verified => o.tolerance = "pass" ∧ ∀ r ∈ s.rows, r.group = none
  | .grouped => o.tolerance = "pass" ∧ ∃ r ∈ s.rows, r.group ≠ none
  | .fallback => o.tolerance = "budget_exhausted" ∧ o.splits = 128 ∧ nontrivial s ∧ ∀ r ∈ s.rows, r.group = none

theorem policy_sound (s : Source) (o : Observed n) (k : Claim) (h : policy s o = some k) :
    Allowed s o k := by
  have eq : independent s ↔ ∀ r ∈ s.rows, r.group = none := by simp [independent]
  simp only [policy, exhausted, decide_eq_true_eq] at h
  split at h
  · split at h
    · cases h
      exact ⟨by assumption, eq.mp (by assumption)⟩
    · cases h
      rename_i hn
      exact ⟨by assumption, by simpa [eq] using hn⟩
  · split at h
    · cases h
      rename_i budget
      exact ⟨budget.1.1,budget.1.2.1,budget.1.2.2,eq.mp budget.2⟩
    · contradiction

private theorem required {p : Prop} [Decidable p] {v : Option Claim} {k : Claim}
    (ok : (if p then v else none) = some k) : p ∧ v = some k := by
  split at ok
  · exact ⟨by assumption, ok⟩
  · contradiction

variable {R : Type} [CommRing R] [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

omit [LawfulOrderLT R] [OrderedRing R] in
theorem training_bound (e : Embedding R) {s : Study n} {m : Model} {ex : Exhibit}
    (ok : BoxResult e s m ex .accept) (x : Point R) (hx : Inside e.cast s.box x) :
    ∃ i, leverage (liftM e.cast m.inv.matrix) (features x) ≤
         leverage (liftM e.cast m.inv.matrix) (liftM e.cast (design s.points) i) := by
  obtain ⟨_,fit,_,_,_,_,claim⟩ := ok
  obtain ⟨_,_,_,_,_,_,⟨i,hi⟩,_⟩ := fit
  exact ⟨i, le_trans (claim x hx).2.1 (le_of_eq hi)⟩

structure Agreement (e : Embedding R) (raw observed cert : String) (r : Replay) (k : Claim) : Prop where
  echo : ∃ tail, tokens cert = tokens raw ++ tail ∧ parse boxProof tail = some r.proof
  input : parse source (tokens raw) = some r.input
  derived : derive r.input = some r.data
  observedData : parse (receipt r.input r.data) (tokens observed) = some r.actual
  center : r.actual.center = "pass"
  clean : r.actual.clean
  coordinates : codedRead r.data.center r.actual.codes
  allowed : Allowed r.input r.actual k
  rows : ∀ i, fitsRead r.data r.actual i
  displayed : sameCell r.actual.estimate r.actual.displayed r.actual.quantum
  prediction : sameCell (dot (features r.data.center) r.proof.model.b) r.actual.displayed r.actual.quantum
  box : BoxResult e r.data.study r.proof.model r.proof.exhibit .accept

theorem agreement_sound (e : Embedding R) (raw observed cert : String) (r : Replay) (k : Claim)
    (h : decode raw observed cert = some r) (ok : r.claim r.result = some k) :
    Agreement e raw observed cert r k := by
  simp only [Replay.claim, Replay.result, Replay.matches, decide_eq_true_eq] at ok
  obtain ⟨⟨accept,a,clean,codes,rows,label,mean⟩,ha⟩ := required ok
  have result := box_sound e r.data.study r.proof.model r.proof.exhibit (by rw [accept]; decide)
  rw [accept] at result
  suffices (∃ tail, tokens cert = tokens raw ++ tail ∧ parse boxProof tail = some r.proof) ∧
      parse source (tokens raw) = some r.input ∧ derive r.input = some r.data ∧
      parse (receipt r.input r.data) (tokens observed) = some r.actual from
    ⟨this.1,this.2.1,this.2.2.1,this.2.2.2,a,clean,codes,policy_sound _ _ _ ha,rows,label,mean,result⟩
  clear accept a clean codes rows label mean result ok ha
  simp [decode, Option.bind_eq_some_iff] at h
  obtain ⟨eq,s,hs,d,hd,o,ho,c,hc,rfl⟩ := h
  simp [guard] at eq
  have echo := List.take_append_drop (tokens raw).length (tokens cert)
  rw [eq] at echo
  exact ⟨⟨_,echo.symm,hc⟩,hs,hd,ho⟩

def label (k : Claim) (maximum : Rat) : String × UInt32 :=
  match k with
  | .verified =>
    if maximum = 1 then ("verified (training leverage 1)", 5) else ("verified", 0)
  | .grouped => ("calculation_only grouped", 3)
  | .fallback =>
    if maximum = 1 then ("fallback (training leverage 1)", 6) else ("fallback", 4)

def verdict (raw observed cert : String) : String × UInt32 :=
  match decode raw observed cert with
  | none => ("reject", 1)
  | some r =>
    let out := r.result
    match r.claim out with
    | some k => label k r.proof.model.H
    | none =>
      let reason := if out != .accept then out.output.1
        else if r.matches && exhausted r.input r.actual && !independent r.input then "grouped"
        else "mismatch"
      ("withheld " ++ reason, 2)

end Spike.Linear.Live

open Spike.Linear.Live in
def main (args : List String) : IO UInt32 := do
  let [raw, observed, cert] := args | throw (IO.userError "expected snapshot, receipt and proof")
  let (result, code) := verdict (← IO.FS.readFile raw) (← IO.FS.readFile observed) (← IO.FS.readFile cert)
  IO.println result
  return code
