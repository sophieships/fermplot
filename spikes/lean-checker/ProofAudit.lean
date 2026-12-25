import Lean

/-!
Axiom audit of compiled modules, run by `audit_proofs.py`:

    lean --run ProofAudit.lean ROOT MODULE... [-- EXTRA_ROOT...]

`collectAxioms` answers for imported declarations from a table stored in the `.olean`, so this
walks the types and proof terms itself.
-/

open Lean System

namespace ProofAudit

def allowed : List Name := [``propext, ``Classical.choice, ``Quot.sound]

structure Target where
  name : Name
  data : ModuleData

/-- Groups targets into sets that one environment can hold, since entrypoints all define `main`. -/
def batches (targets : Array Target) : Array (Array Target) := Id.run do
  let byName : Std.HashMap Name Target := .ofList (targets.toList.map fun t => (t.name, t))
  let mut bins : Array (Array Target × Std.HashMap Name Name) := #[]
  for t in targets do
    let mut closure : Array Target := #[t]
    let mut seen : NameSet := NameSet.empty.insert t.name
    let mut i := 0
    while h : i < closure.size do
      for imp in closure[i].data.imports do
        if let some dep := byName[imp.module]? then
          unless seen.contains dep.name do
            seen := seen.insert dep.name
            closure := closure.push dep
      i := i + 1
    let mut owned : Array (Name × Name) := #[]
    for m in closure do
      for c in m.data.constants do
        -- Lean accepts the same generated theorem from two modules.
        unless c matches .thmInfo _ do owned := owned.push (c.name, m.name)
    let fits := fun (bin : Array Target × Std.HashMap Name Name) =>
      owned.all fun (c, m) => bin.2.getD c m == m
    let slot := (bins.findIdx? fits).getD bins.size
    if slot == bins.size then bins := bins.push (#[], {})
    bins := bins.modify slot fun (ts, owners) => (ts.push t, owners.insertMany owned)
  return bins.map (·.1)

structure Walk where
  uses : Std.HashMap Name (Array Name) := {}
  axioms : Array Name := #[]
  missing : Array Name := #[]

/-- Every constant reachable from `roots` through types, values and constructors. -/
def walk (env : Environment) (roots : Array (Name × ConstantInfo)) : Walk := Id.run do
  let mut w : Walk := {}
  let mut seen : Std.HashSet Name := .ofArray (roots.map (·.1))
  let mut stack := roots
  while !stack.isEmpty do
    let (key, info) := stack.back!
    stack := stack.pop
    let deps := info.getUsedConstantsAsSet.toArray
    w := { w with uses := w.uses.insert key deps }
    if info matches .axiomInfo _ then w := { w with axioms := w.axioms.push key }
    for d in deps do
      unless seen.contains d do
        seen := seen.insert d
        match env.find? d with
        | some i => stack := stack.push (d, i)
        | none => w := { w with missing := w.missing.push d }
  return w

/-- For each constant that reaches `bad`, the next step on a shortest path to it. -/
def blame (uses : Std.HashMap Name (Array Name)) (bad : Name) : Std.HashMap Name Name := Id.run do
  let mut users : Std.HashMap Name (Array Name) := {}
  for (c, ds) in uses do
    for d in ds do users := users.alter d fun us => some ((us.getD #[]).push c)
  let mut next : Std.HashMap Name Name := .ofList [(bad, bad)]
  let mut queue := #[bad]
  let mut i := 0
  while h : i < queue.size do
    let c := queue[i]
    for u in users.getD c #[] do
      unless next.contains u do
        next := next.insert u c
        queue := queue.push u
    i := i + 1
  return next

def path (next : Std.HashMap Name Name) (start : Name) : Array Name := Id.run do
  let mut p := #[start]
  for _ in [0:next.size] do
    let some n := next[p.back!]? | break
    if n == p.back! then break
    p := p.push n
  return p

structure Totals where
  modules : Nat := 0
  theorems : Nat := 0
  others : Nat := 0
  axioms : NameSet := {}
  failures : Nat := 0

def shownPerModule : Nat := 10

def auditBatch (env : Environment) (batch : Array Target) (totals : Totals) : IO Totals := do
  let mut totals := totals
  let mut roots : Array (Name × ConstantInfo) := #[]
  let mut owned : Array (Name × Array Name) := #[]
  for t in batch do
    let some idx := env.getModuleIdx? t.name | throw <| .userError s!"{t.name} was not imported"
    let mut keys := #[]
    for c in t.data.constants do
      -- A theorem repeated in another module is hidden from `env.find?`; keep this copy apart.
      let key := if env.getModuleIdxFor? c.name == some idx then c.name
        else .str c.name s!"(copy in {t.name})"
      keys := keys.push key
      roots := roots.push (key, c)
    owned := owned.push (t.name, keys)
  let w := walk env roots
  let standard := fun a => allowed.contains a &&
    ((env.getModuleIdxFor? a).any fun i => env.header.moduleNames[i.toNat]!.getRoot == `Init)
  let bad := w.axioms.filter (!standard ·) ++ w.missing
  let blames := bad.map fun a => (a, blame w.uses a)
  for (t, (_, keys)) in batch.zip owned do
    let thms := t.data.constants.filter (· matches .thmInfo _)
    let priv := thms.filter (isPrivateName ·.name)
    let gen := thms.filter fun c => (privateToUserName c.name).isInternalDetail
    let mut lines : Array (Nat × String) := #[]
    for k in keys do
      for (a, next) in blames do
        if next.contains k then
          let p := path next k
          let what := if w.missing.contains a then "unknown constant" else "axiom"
          let line := if p.size == 1 then s!"declares axiom {a}"
            else s!"{what} {a}: {" -> ".intercalate (p.toList.map toString)}"
          lines := lines.push (p.size, line)
    IO.println s!"{if lines.isEmpty then "ok  " else "FAIL"} {t.name}: {thms.size} theorems ({
      priv.size} private, {gen.size} generated), {t.data.constants.size - thms.size} other declarations"
    let sorted := lines.qsort (·.1 < ·.1)
    for (_, line) in sorted.extract 0 shownPerModule do IO.println s!"       {line}"
    if lines.size > shownPerModule then
      IO.println s!"       ... and {lines.size - shownPerModule} more"
    totals := { totals with
      modules := totals.modules + 1
      theorems := totals.theorems + thms.size
      others := totals.others + (t.data.constants.size - thms.size)
      failures := totals.failures + lines.size }
  return { totals with axioms := w.axioms.foldl (·.insert ·) totals.axioms }

def load (batch : Array Target) : IO Environment :=
  importModules (batch.map fun t => { module := t.name }) {} (loadExts := false) (level := .private)

def run (root : FilePath) (names : List Name) (extra : List FilePath) : IO UInt32 := do
  searchPathRef.modify fun sp => root :: extra ++ sp
  let mut targets := #[]
  for name in names do
    let file := modToFilePath root name "olean"
    let found ← findOLean name
    unless (← IO.FS.realPath found) == (← IO.FS.realPath file) do
      throw <| .userError s!"{name} resolves to {found}, not {file}"
    let (data, _) ← readModuleData file
    if data.isModule then
      throw <| .userError s!"{name} uses the module system, whose proofs live in another file"
    targets := targets.push { name, data }
  let mut totals : Totals := {}
  let mut environments := 0
  let mut imported : NameSet := {}
  for batch in batches targets do
    let combined ← try pure (some (← load batch))
      catch e => if batch.size == 1 then throw e else pure none
    let parts := if combined.isSome then #[batch] else batch.map fun t => #[t]
    for part in parts do
      let env ← match combined with
        | some env => pure env
        | none => load part
      environments := environments + 1
      totals ← auditBatch env part totals
      for m in env.header.moduleNames do imported := imported.insert m
  let mut unlisted := #[]
  for m in imported do
    unless names.contains m do
      if ← (modToFilePath root m "olean").pathExists then unlisted := unlisted.push m
  unless unlisted.isEmpty do
    IO.println s!"note: imported from {root} but not listed: {unlisted}"
  IO.println s!"{if totals.failures == 0 then "PASS" else "FAIL"} {root}: {totals.modules} modules, {
    totals.theorems} theorems, {totals.others} other declarations, {totals.failures} refusals, {
    environments} environments; axioms reached: {totals.axioms.toList}"
  return if totals.failures == 0 && totals.modules == names.length then 0 else 1

end ProofAudit

def main (args : List String) : IO UInt32 := do
  let (own, extra) := args.span (· != "--")
  match own with
  | root :: names@(_ :: _) =>
    ProofAudit.run root (names.map String.toName) (extra.drop 1 |>.map FilePath.mk)
  | _ => throw <| .userError "usage: ProofAudit.lean ROOT MODULE... [-- EXTRA_ROOT...]"
