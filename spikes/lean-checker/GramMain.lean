import Surface
import Contrast
import Input

open Std Lean.Grind
namespace Spike.Linear

inductive Request where
  | fit {n p : Nat} (X : Mat n p Rat) (y : Vec n Rat) (kind : Target)
      (q : Vec p Rat) (l : Option Threshold)
  | contrast {n p : Nat} (X : Mat n p Rat) (q : Vec p Rat) (identified : Bool)
  | peak {n : Nat} (s : Study n)

def Proof : Request → Type
  | .fit (p := p) .. => Claim p
  | .contrast (n := n) (p := p) .. => Evidence n p
  | .peak _ => Peak

private abbrev Read := StateT (List String) Option

private def word : Read String
  | s :: rest => some (s, rest)
  | [] => none

private def rat : Read Rat := do StateT.lift (number (← word))

private def count : Read Nat := do
  let n ← StateT.lift (← word).toNat?
  guard (0 < n ∧ n ≤ (← get).length)
  return n

private def vec (n : Nat) (read : Read α) : Read (Vec n α) := do
  let xs := (← (List.range n).mapM (fun _ => read)).toArray
  if h : xs.size = n then return fun i => xs[i.val]'(h.symm ▸ i.isLt)
  else failure

private def interval : Read Interval := do return ⟨← rat, ← rat⟩
private def point : Read (Point Rat) := do return ⟨← rat, ← rat, ← rat⟩

private def threshold : Read (Option Threshold) := do
  match ← word with
  | "none" => return none
  | "upper" => return some ⟨.upper, ← rat, ← interval⟩
  | "lower" => return some ⟨.lower, ← rat, ← interval⟩
  | _ => failure

def request : Read Request := do
  let mode ← word
  let revision ← word
  let response ← word
  let n ← count
  if mode = "peak-v1" then
    guard ((← word) = "A")
    let a ← word
    guard ((← word) = "B")
    let b ← word
    guard ((← word) = "C")
    let c ← word
    let box : Box := ⟨← interval, ← interval, ← interval⟩
    let l ← threshold
    let rows ← vec n (do return (← point, ← rat))
    return .peak ⟨revision, ⟨a,b,c⟩, response, box, l, fun i => (rows i).1, fun i => (rows i).2⟩
  let p ← count
  let names ← (List.range p).mapM (fun _ => word)
  guard names.Nodup
  let q ← vec p rat
  match mode with
  | "identified-v1" | "alias-v1" =>
    return .contrast (← vec n (vec p rat)) q (mode == "identified-v1")
  | "prediction-v1" | "effect-v1" =>
    let l ← threshold
    let rows ← vec n (do return (← vec p rat, ← rat))
    let kind := if mode = "effect-v1" then Target.effect else .prediction
    return .fit (fun i => (rows i).1) (fun i => (rows i).2) kind q l
  | _ => failure

private def claim (p : Nat) : Read (Claim p) := do
  let integer : Read Int := do StateT.lift (← word).toInt?
  let inv : Inverse p := ⟨← integer, ← vec p (vec p integer)⟩
  return ⟨inv, ← vec p rat, ← rat, ← rat, ← rat, ← rat⟩

def submitted : (r : Request) → Read (Proof r)
  | .fit (p := p) .. => claim p
  | .contrast (n := n) (p := p) _ _ positive => do
    let v ← vec p rat
    if positive then return Evidence.weights v (← vec n rat)
    else return Evidence.alias v
  | .peak _ => do
    let c ← claim 10
    guard ((← word) = "witness")
    let x ← point
    let tree ← readTree (← get).length
    return (⟨c, x, tree⟩ : Peak)

def parse (read : Read α) (ts : List String) : Option α := do
  let (x, []) ← read.run ts | none
  return x

def evidenceKind : Evidence n p → Bool
  | .weights .. => true
  | .alias .. => false

def judge : (r : Request) → Proof r → Verdict
  | .fit X y kind q l, c => fit X y kind q l c
  | .contrast X q positive, ev =>
    if evidenceKind ev = positive ∧ contrast X q ev then .accept else .reject
  | .peak s, k => peak s k

variable {R : Type} [CommRing R] [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]
variable (e : Embedding R)

def Meaning : (r : Request) → Proof r → Verdict → Prop
  | .fit X y kind q l, c, out => FitResult e X y kind q l c out
  | .contrast X q positive, ev, out =>
    out = .accept ∧ evidenceKind ev = positive ∧ ContrastResult e X q ev
  | .peak s, k, out => PeakResult e s k out

theorem judge_sound (r : Request) (c : Proof r) (ok : judge r c ≠ .reject) :
    Meaning e r c (judge r c) := by
  cases r with
  | fit => exact fit_sound e _ _ _ _ _ _ ok
  | peak => exact peak_sound e _ _ ok
  | contrast =>
    simp only [judge, Meaning] at *
    split at ok
    · rename_i h
      exact ⟨ite_eq_left h, h.1, contrast_sound e _ _ _ h.2⟩
    · contradiction

def verifyRows (raw cert : String) : Verdict :=
  let a := tokens raw
  let b := tokens cert
  if b.take a.length = a then
    match parse request a with
    | some r =>
      match parse (submitted r) (b.drop a.length) with
      | some c => judge r c
      | none => .reject
    | none => .reject
  else .reject

theorem verifyRows_sound (raw cert : String) (ok : verifyRows raw cert ≠ .reject) :
    ∃ r c tail, tokens cert = tokens raw ++ tail ∧ parse request (tokens raw) = some r ∧
      parse (submitted r) tail = some c ∧ Meaning e r c (verifyRows raw cert) := by
  simp only [verifyRows] at ok ⊢
  split at ok
  · rename_i same
    rw [ite_eq_left same]
    split at ok
    · rename_i r hr
      simp only [hr]
      split at ok
      · rename_i c hc
        have h := List.take_append_drop (tokens raw).length (tokens cert)
        rw [same] at h
        refine ⟨r, c, _, h.symm, rfl, hc, ?_⟩
        simpa only [hc] using judge_sound e r c ok
      · contradiction
    · contradiction
  · contradiction

end Spike.Linear

def main := Spike.runCli Spike.Linear.verifyRows
