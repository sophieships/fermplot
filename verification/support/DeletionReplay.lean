import Deletion
import Exact
import Reader

namespace Support.Deletion

variable {n p : Nat}

def Outcome (Y : Mat n p Rat) (t : Fin p) : Option Rat → Prop
  | none => Deficient Y
  | some v => ∃ K, Inverse Y K ∧ K t t = v

structure Record (n p : Nat) where
  fit : Fit n p
  existing : Nat
  target : Fin p
  losses : Vec n (Option Rat)
  worst : Option Rat

namespace Record

variable (r : Record n p)

def loss (i : Fin n) : Option Rat :=
  let x : Vec p Rat := r.fit.design i
  let H := r.fit.inverse
  if form H x = 1 then none else some (update H x r.target r.target)

def bounded : Option Rat → Option Rat → Bool
  | _, none => true
  | none, some _ => false
  | some v, some w => decide (v ≤ w)

def check : Bool :=
  r.fit.valid && decide (
    (∀ i, r.losses i = r.loss i) ∧
    (∃ i, r.existing ≤ i.val ∧ r.losses i = r.worst) ∧
    (∀ i, r.existing ≤ i.val → bounded (r.losses i) r.worst))

def Correct : Prop :=
  r.fit.valid ∧
  (∀ i, Outcome (remove r.fit.design i) r.target (r.losses i)) ∧
  (∃ i, r.existing ≤ i.val ∧ Outcome (remove r.fit.design i) r.target r.worst) ∧
  (∀ w, r.worst = some w → ∀ i : Fin n, r.existing ≤ i.val →
    ∃ K : Mat p p Rat, Inverse (remove r.fit.design i) K ∧ K r.target r.target ≤ w)

theorem sound (ok : r.check) : r.Correct := by
  simp only [check, Bool.and_eq_true, decide_eq_true_eq] at ok
  obtain ⟨fit, eq, ⟨j, proposed, attained⟩, upper⟩ := ok
  have inv : Inverse (r.fit.design (R := Rat)) r.fit.inverse := inverse_correct fit
  have outcomes (i : Fin n) : Outcome (remove r.fit.design i) r.target (r.losses i) := by
    simp only [eq, loss]
    split
    · exact (inv.loss_iff i).mpr (by assumption)
    · exact ⟨_, inv.update_inverse i (by assumption), rfl⟩
  refine ⟨fit, outcomes, ⟨j, proposed, attained ▸ outcomes j⟩, ?_⟩
  intro w finite i eligible
  have bound := upper i eligible
  have result := outcomes i
  rw [finite] at bound
  cases value : r.losses i with
  | none => simp [value, bounded] at bound
  | some v =>
    rw [value, bounded, decide_eq_true_eq] at bound
    rw [value, Outcome] at result
    obtain ⟨K, h, rfl⟩ := result
    exact ⟨K, h, bound⟩

private def replicated : Record 3 1 :=
  let rows : Mat 3 1 Int := fun i _ => if i = 2 then 2 else 1
  let losses : Vec 3 (Option Rat) := fun i => some (if i = 2 then 1/2 else 1/5)
  ⟨⟨rows, 1, fun _ _ => 1, 6, 4⟩, 0, 0, losses, some (1/2)⟩

theorem deletion_example :
    ∃ r : Record 3 1, r.worst = some (1/2) ∧ r.check ∧ r.Correct := by
  have ok : replicated.check = true := by decide +kernel
  exact ⟨replicated, rfl, ok, sound _ ok⟩

theorem wrong_maximum_rejected :
    { replicated with worst := some (1/5) }.check = false := by decide +kernel

end Record

private def readLoss : Read (Option Rat) := do
  if ← flag then return some (← rat)
  return none

structure Submission where
  n : Nat
  p : Nat
  record : Record n p

def read : Read Submission := do
  let n ← count
  let p ← count
  let scale ← positive
  let rows ← vec n (vec p (coordinate scale))
  let fit : Fit n p := ⟨rows, scale, ← vec p (vec p int), ← positive, ← int⟩
  let existing ← StateT.lift (← word).toNat?
  let target ← StateT.lift (← word).toNat?
  if h : target < p then
    return ⟨n, p, fit, existing, ⟨target, h⟩, ← vec n readLoss, ← readLoss⟩
  else failure

def parse (line : String) : Option Submission := do
  let (s, []) ← read.run (line.splitOn " ") | none
  return s

def accept (line : String) : Bool :=
  match parse line with
  | some s => s.record.check
  | none => false

theorem accept_sound (line : String) (ok : accept line) :
    ∃ s, parse line = some s ∧ s.record.Correct := by
  unfold accept at ok
  split at ok
  · exact ⟨_, by assumption, Record.sound _ ok⟩
  · contradiction

end Support.Deletion
