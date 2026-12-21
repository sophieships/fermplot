import BoxVerify
import Quantile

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
  guard (0 ≤ s.width)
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
  guard ((status = "completed" ∨ status = "draft") ∧ (role = "treatment" ∨ role = "control"))
  guard (design = "factorial" ∨ design = "center_point")
  let unit ← word
  let group ← match ← word with
    | "independent" => pure none
    | "grouped" => do pure (some (← word))
    | _ => failure
  return (id, some ⟨id, unit, group, ← point, ← rat⟩)

def source : Read Source := do
  guard ((← word) = "experiment-v1")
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
  critical : Interval

def derive (s : Source) : Option Derived := do
  let rows ← aggregate s.rows
  let t ← quantile (rows.length-10)
  let coding : Box := ⟨← basis rows Point.a, ← basis rows Point.b, ← basis rows Point.c⟩
  let r := rows.get
  let study : Study rows.length :=
    ⟨s.revision, s.settings.map Setting.unit, s.unit, zip limits coding s.settings,
     some ⟨s.side,s.limit,t⟩, fun i => zip code coding (r i).levels, fun i => (r i).mean⟩
  return ⟨_, study, r, coding, zip code coding (s.settings.map Setting.value), t⟩

structure Observed where
  t : Rat
  center : String
  tolerance : String
  estimate : Rat
  displayed : Rat
  quantum : Rat

private def matchAxis (s : Setting) (coding : Interval) : Read Unit := do
  guard ((← setting) = s)
  guard ((← interval) = coding)

private def matchRow (b : Batch) (x : Point Rat) (origin : Rat) : Read Unit := do
  guard ((← word) = b.id)
  guard ((← point) = b.levels)
  let members ← (List.range (← count)).mapM fun _ => do pure (← word, ← rat)
  guard (members = b.members)
  let row ← vec 10 rat
  guard (∀ j, row j = features x j)
  guard ((← rat) + origin = b.mean)

def receipt (s : Source) (d : Derived) : Read Observed := do
  guard ((← word) = s.revision)
  guard ((← word) = s.response)
  guard ((← word) = s.unit)
  guard ((← word) = (if s.side = .upper then "upper" else "lower"))
  guard ((← rat) = s.limit)
  guard ((← count) = d.n - 10)
  let t ← rat
  matchAxis s.settings.a d.coding.a
  matchAxis s.settings.b d.coding.b
  matchAxis s.settings.c d.coding.c
  let origin ← rat
  for i in List.finRange d.n do
    matchRow (d.batches i) (d.study.points i) origin
  return ⟨t, ← word, ← word, ← rat, ← rat, ← rat⟩

-- Both numbers must be strictly inside the same four-significant-figure rounding cell.
def sameCell (v label q : Rat) : Bool :=
  decide (q ∈ ([1/1000000,1/100000,1/10000,1/1000,1/100,1/10,1,10,100] : List Rat) ∧
    (label/q).den = 1 ∧ 1000*q ≤ v ∧ v < 10000*q ∧ label-q/2 < v ∧ v < label+q/2)

def matchesRead (d : Derived) (o : Observed) (m : Model) :=
  decide (o.center = "pass" ∧ o.tolerance = "pass" ∧
    d.critical.lo ≤ o.t ∧ o.t ≤ d.critical.hi) &&
  sameCell o.estimate o.displayed o.quantum &&
  sameCell (dot (features d.center) m.b) o.displayed o.quantum

structure Replay where
  input : Source
  data : Derived
  actual : Observed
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

def Replay.agrees (r : Replay) (out : Answer) :=
  out == .accept && matchesRead r.data r.actual r.proof.model

variable {R : Type} [CommRing R] [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

theorem agreement_sound (e : Embedding R) (raw observed cert : String) (r : Replay)
    (h : decode raw observed cert = some r) (ok : r.agrees r.result) :
    (∃ tail, tokens cert = tokens raw ++ tail ∧ parse boxProof tail = some r.proof) ∧
    parse source (tokens raw) = some r.input ∧ derive r.input = some r.data ∧
    parse (receipt r.input r.data) (tokens observed) = some r.actual ∧
    r.actual.center = "pass" ∧ r.actual.tolerance = "pass" ∧
    r.data.critical.lo ≤ r.actual.t ∧ r.actual.t ≤ r.data.critical.hi ∧
    sameCell r.actual.estimate r.actual.displayed r.actual.quantum ∧
    sameCell (dot (features r.data.center) r.proof.model.b) r.actual.displayed r.actual.quantum ∧
    BoxResult e r.data.study r.proof.model r.proof.exhibit .accept := by
  simp only [Replay.agrees, Replay.result, Bool.and_eq_true, beq_iff_eq, matchesRead,
    decide_eq_true_eq] at ok
  obtain ⟨accept, ⟨⟨a,b,t⟩,label⟩,mean⟩ := ok
  have result := box_sound e r.data.study r.proof.model r.proof.exhibit (by rw [accept]; decide)
  rw [accept] at result
  suffices (∃ tail, tokens cert = tokens raw ++ tail ∧ parse boxProof tail = some r.proof) ∧
      parse source (tokens raw) = some r.input ∧ derive r.input = some r.data ∧
      parse (receipt r.input r.data) (tokens observed) = some r.actual from
    ⟨this.1,this.2.1,this.2.2.1,this.2.2.2,a,b,t.1,t.2,label,mean,result⟩
  clear accept a b t label mean result
  simp [decode, Option.bind_eq_some_iff] at h
  obtain ⟨eq,s,hs,d,hd,o,ho,c,hc,rfl⟩ := h
  simp [guard] at eq
  have echo := List.take_append_drop (tokens raw).length (tokens cert)
  rw [eq] at echo
  exact ⟨⟨_,echo.symm,hc⟩,hs,hd,ho⟩

end Spike.Linear.Live

open Spike.Linear.Live in
def main (args : List String) : IO UInt32 := do
  let [raw, observed, cert] := args | throw (IO.userError "expected snapshot, receipt and proof")
  let some r := decode (← IO.FS.readFile raw) (← IO.FS.readFile observed) (← IO.FS.readFile cert)
    | IO.println "reject"; return 1
  let out := r.result
  if r.agrees out then
    IO.println "verified"
    return 0
  let reason := if out == .accept then "mismatch" else out.output.1
  IO.println s!"withheld {reason}"
  return 2
