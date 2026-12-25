import Sensitivity
import StudyInput

open Lean.Grind Std
namespace Spike.Linear

variable {n m p c : Nat} {R : Type} [CommRing R]

/-- `peak` bounds the pool sensitivity before division by `inverse.d ^ 2`. -/
structure Sensitivity (p : Nat) where
  inverse : Inverse p
  peak : Rat

def duals (D : Inverse p) (Q : Mat m p Rat) : Mat m p Rat := fun l => mv D.scaled (Q l)

theorem scaled_symmetric {X : Mat n p Rat} {D : Inverse p} (ok : gramCheck X D) :
    tr D.scaled = D.scaled := by
  rw [gramCheck_iff] at ok
  have hd : (D.d : Rat) ≠ 0 := Rat.ne_of_gt (Rat.intCast_pos.mpr ok.1)
  have solve (j : Fin p) : mv (gram X) (tr D.scaled j) = fun i => unit j i * (D.d : Rat) := by
    funext i
    refine (ok.2 i j).trans ?_
    by_cases h : i = j
    · simp [unit, h, Rat.one_mul]
    · simp [unit, h, Ne.symm h, Rat.zero_mul]
  funext i j
  have h := gram_swap X (tr D.scaled i) (tr D.scaled j)
  rw [solve, solve, scale_dot, dot_scale, dot_unit, dot_comm, dot_unit] at h
  have h := congrArg (· * (D.d : Rat)⁻¹) h
  simp only [Rat.mul_assoc, Rat.mul_inv_cancel _ hd, Rat.mul_one] at h
  exact h.symm

/-- `total` in constant space, for the long sums over prediction rows. -/
def sum (x : Vec n Rat) : Rat := Fin.foldl n (fun s i => s + x i) 0

theorem sum_eq (x : Vec n Rat) : sum x = total x := by
  have h (s : Rat) : Fin.foldl n (fun s i => s + x i) s = s + total x := by
    induction n generalizing s with
    | zero => simp [total, Rat.add_zero]
    | succ n ih => rw [Fin.foldl_succ, ih fun i => x i.succ, total, Rat.add_assoc]
  exact (h 0).trans (Rat.zero_add _)

def efficiencyCheck (X : Mat n p Rat) (free : Vec n Bool) (P : Mat c p Rat) (Q : Mat m p Rat)
    (s : Sensitivity p) (r : Rat) : Bool :=
  let C := s.inverse.scaled
  let W : Vector (Vector Rat p) p := .ofFn fun i => .ofFn fun j => sum fun l => Q l i * Q l j
  let A : Vector (Vector Rat p) p := .ofFn fun i => .ofFn fun j => dot (C i) fun k => W[k][j]
  let V : Vector (Vector Rat p) p := .ofFn fun i => .ofFn fun j => dot (fun k => A[i][k]) (tr C j)
  let G : Mat p p Rat := fun i j => V[i][j]
  gramCheck X s.inverse && decide (0 ≤ r ∧ 0 ≤ s.peak ∧
    (∀ x, dot (mv (tr G) (P x)) (P x) ≤ s.peak) ∧
    r * (frob G (gram (held X free)) + units free * s.peak) ≤
      s.inverse.d * frob C fun i j => W[i][j])

theorem efficiencyCheck_iff (X : Mat n p Rat) (free : Vec n Bool) (P : Mat c p Rat)
    (Q : Mat m p Rat) (s : Sensitivity p) (r : Rat) :
    efficiencyCheck X free P Q s r ↔ gramCheck X s.inverse ∧ 0 ≤ r ∧ 0 ≤ s.peak ∧
      (∀ x, gain (duals s.inverse Q) (P x) ≤ s.peak) ∧
      r * (energy (held X free) (duals s.inverse Q) + units free * s.peak) ≤
        s.inverse.d * pairing Q (duals s.inverse Q) := by
  let C := s.inverse.scaled
  have hW : (fun i j => sum fun l => Q l i * Q l j) = gram Q :=
    funext fun i => funext fun j => sum_eq _
  have form : efficiencyCheck X free P Q s r = (gramCheck X s.inverse && decide (0 ≤ r ∧
      0 ≤ s.peak ∧ (∀ x, dot (mv (tr (mul (mul C (gram Q)) C)) (P x)) (P x) ≤ s.peak) ∧
      r * (frob (mul (mul C (gram Q)) C) (gram (held X free)) + units free * s.peak) ≤
        s.inverse.d * frob C (gram Q))) := by
    rw [← hW]
    simp only [efficiencyCheck, Fin.getElem_fin, Vector.getElem_ofFn]
    rfl
  rw [form, Bool.and_eq_true, decide_eq_true_eq]
  refine and_congr_right fun ok => ?_
  simp only [C, prediction_gradient _ (scaled_symmetric ok), frob_prior, pool_gain]
  rw [frob_moment]
  rfl

section
variable [LE R] [LT R] (e : Embedding R)

theorem cast_total (x : Vec n Rat) : e.cast (total x) = total (liftV e.cast x) := by
  induction n with
  | zero => exact e.zero
  | succ n ih =>
    simp only [total, e.add, ih]
    rfl

theorem cast_pairing (Q Z : Mat m p Rat) :
    e.cast (pairing Q Z) = pairing (liftM e.cast Q) (liftM e.cast Z) := by
  rw [pairing, cast_total]
  exact congrArg total (funext fun l => cast_dot e _ _)

theorem cast_gain (U : Mat m p Rat) (x : Vec p Rat) :
    e.cast (gain U x) = gain (liftM e.cast U) (liftV e.cast x) := by
  rw [gain, cast_total]
  refine congrArg total (funext fun l => ?_)
  change e.cast (_ * _) = _
  rw [e.mul, cast_dot]
  rfl

theorem cast_energy (F : Mat n p Rat) (U : Mat m p Rat) :
    e.cast (energy F U) = energy (liftM e.cast F) (liftM e.cast U) := by
  rw [energy, cast_total]
  refine congrArg total (funext fun l => ?_)
  change e.cast (dot _ _) = _
  rw [cast_dot, cast_mv]
  rfl

theorem cast_held (X : Mat n p Rat) (free : Vec n Bool) :
    liftM e.cast (held X free) = held (liftM e.cast X) free := by
  funext i j
  simp only [liftM, liftV, held]
  split
  · exact e.zero
  · rfl

theorem cast_units (free : Vec n Bool) : e.cast (units free) = units free := by
  rw [units, cast_total]
  refine congrArg total (funext fun i => ?_)
  simp only [liftV]
  split
  · exact e.one
  · exact e.zero

theorem cast_duals (D : Inverse p) (hd : 0 < D.d) (Q : Mat m p Rat) :
    liftM e.cast (duals D Q) =
      fun l i => mv (liftM e.cast D.matrix) (liftV e.cast (Q l)) i * e.cast D.d := by
  have hd : (D.d : Rat) ≠ 0 := Rat.ne_of_gt (Rat.intCast_pos.mpr hd)
  funext l i
  rw [← cast_mv]
  change e.cast (dot (D.scaled i) (Q l)) = e.cast (dot (D.matrix i) (Q l)) * _
  rw [← e.mul, ← scale_dot]
  congr 2
  funext j
  simp only [Inverse.matrix]
  rw [Rat.mul_assoc, Rat.inv_mul_cancel _ hd, Rat.mul_one]
end

variable [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]
variable (e : Embedding R)

/-- `r` is a lower bound on every feasible competitor's variance relative to the proposal's. -/
def EfficiencyResult (X : Mat n p Rat) (free : Vec n Bool) (P : Mat c p Rat) (Q : Mat m p Rat)
    (r : Rat) : Prop :=
  let A := liftM e.cast X
  let C := liftM e.cast Q
  ∃ v, Variance (gram A) C v ∧ ∀ N, Feasible (held A free) (liftM e.cast P) (units free) N →
    ∀ v', Variance N C v' → e.cast r * v ≤ v'

theorem energy_duals {X : Mat n p Rat} {D : Inverse p} (ok : gramCheck X D) (Q : Mat m p Rat) :
    energy X (duals D Q) = D.d * pairing Q (duals D Q) := by
  have hd := ((gramCheck_iff X D).mp ok).1
  rw [Rat.mul_comm, pairing, ← scale_total]
  refine congrArg total (funext fun l => ?_)
  have hu : mv (gram X) (duals D Q l) = fun i => Q l i * (D.d : Rat) := by
    have h : duals D Q l = fun i => mv D.matrix (Q l) i * (D.d : Rat) :=
      congrFun (cast_duals rationals D hd Q) l
    rw [h, mv_scale]
    exact congrArg (fun z i => z i * (D.d : Rat)) (gram_sound rationals X D ok (Q l))
  rw [adjoint, ← gram_action, hu, scale_dot]

/-- The pool maximum. Sensitivities are squares, so starting from zero changes no pool's value. -/
def top : {c : Nat} → Vec c Rat → Rat
  | 0, _ => 0
  | _ + 1, f => let t := top fun i => f i.succ; if t ≤ f 0 then f 0 else t

theorem top_spec (f : Vec c Rat) : 0 ≤ top f ∧ ∀ x, f x ≤ top f := by
  induction c with
  | zero => exact ⟨Rat.le_refl, fun x => x.elim0⟩
  | succ c ih =>
    have ⟨h, ht⟩ := ih fun i => f i.succ
    simp only [top]
    constructor
    · split <;> grind
    · intro x
      cases x using Fin.cases with
      | zero => split <;> grind
      | succ x => have := ht x; split <;> grind

theorem ratio_checks (X : Mat n p Rat) (free : Vec n Bool) (P : Mat c p Rat) (Q : Mat m p Rat)
    (D : Inverse p) (ok : gramCheck X D) :
    let U := duals D Q
    let peak := top fun x => gain U (P x)
    efficiencyCheck X free P Q ⟨D, peak⟩
      (D.d * pairing Q U / (energy (held X free) U + units free * peak)) := by
  intro U peak
  have hp := top_spec fun x => gain U (P x)
  have hn : 0 ≤ (D.d : Rat) * pairing Q U := by
    rw [← energy_duals ok]
    exact total_nonneg _ fun l => (squares _).1
  have hu : (0 : Rat) ≤ units free := total_nonneg _ fun i => by split <;> decide
  have hl : 0 ≤ energy (held X free) U + units free * peak :=
    Rat.add_nonneg (total_nonneg _ fun l => (squares _).1) (Rat.mul_nonneg hu hp.1)
  rw [efficiencyCheck_iff]
  refine ⟨ok, ?_, hp.1, hp.2, ?_⟩
  · rw [Rat.div_def]
    exact Rat.mul_nonneg hn (Field.IsOrdered.inv_nonneg_iff.mpr hl)
  · change _ / _ * (energy (held X free) U + units free * peak) ≤ (D.d : Rat) * pairing Q U
    by_cases h : energy (held X free) U + units free * peak = 0
    · rw [h, Rat.mul_zero]
      exact hn
    · rw [Rat.div_mul_cancel h]
      exact Rat.le_refl

/-- `limit(gradient)` in `certificates.py`. -/
def limit (G H : Mat p p Rat) (P : Mat c p Rat) (k : Rat) : Rat :=
  frob G H + k * top fun x => dot (mv (tr G) (P x)) (P x)

/-- `(adj * moment).sum() * d / limit(adj @ moment @ adj)`, the I bound before rounding. -/
def predictionBound (X : Mat n p Rat) (free : Vec n Bool) (P : Mat c p Rat) (Q : Mat m p Rat)
    (D : Inverse p) : Rat :=
  let C := D.scaled
  frob C (gram Q) * D.d / limit (mul (mul C (gram Q)) C) (gram (held X free)) P (units free)

/-- `vector[j] * d / limit(outer(vector, vector))`, the target bound before rounding. -/
def targetBound (X : Mat n p Rat) (free : Vec n Bool) (P : Mat c p Rat) (j : Fin p)
    (D : Inverse p) : Rat :=
  let v := tr D.scaled j
  v j * D.d / limit (outer v) (gram (held X free)) P (units free)

private theorem cancel {t a b : R} (ht : 0 < t) (h : t * a ≤ t * b) : a ≤ b := by
  rcases lt_trichotomy a b with hl | hl | hl
  · exact le_of_lt hl
  · exact hl ▸ le_refl _
  · have := OrderedRing.mul_lt_mul_of_pos_left hl ht
    grind

theorem efficiency_sound (X : Mat n p Rat) (free : Vec n Bool) (P : Mat c p Rat)
    (Q : Mat m p Rat) (s : Sensitivity p) (r : Rat) (ok : efficiencyCheck X free P Q s r) :
    EfficiencyResult e X free P Q r := by
  rw [efficiencyCheck_iff] at ok
  obtain ⟨hg, hr, hc, peak, ok⟩ := ok
  have hd := ((gramCheck_iff X s.inverse).mp hg).1
  have ht := e.lt (Rat.intCast_pos.mpr hd)
  have inv := gram_sound e X s.inverse hg
  have hU := cast_duals e s.inverse hd Q
  refine ⟨_, variance_inverse inv _, fun N hN v' hv => ?_⟩
  have hp : pairing (liftM e.cast Q) (liftM e.cast (duals s.inverse Q)) = e.cast s.inverse.d *
      total fun l => dot (liftM e.cast Q l)
        (mv (liftM e.cast s.inverse.matrix) (liftM e.cast Q l)) := by
    rw [hU]
    simp only [pairing, dot_scale]
    rw [CommSemiring.mul_comm, ← scale_total]
    rfl
  have h := dual_bound (held (liftM e.cast X) free) (liftM e.cast P) (liftM e.cast Q)
    (liftM e.cast (duals s.inverse Q)) (units free) (e.cast s.peak) (e.cast r)
    (e.cast s.inverse.d) (by simpa only [e.zero] using e.le hc)
    (fun x => cast_gain e _ (P x) ▸ e.le (peak x))
    (by simpa only [e.zero] using e.le hr)
    (by simpa only [e.mul, e.add, cast_energy, cast_held, cast_units, cast_pairing] using e.le ok)
    hN hv
  rw [e.zero] at ht
  rw [hp] at h
  exact cancel ht (cancel ht (by grind))

theorem predictionBound_sound (X : Mat n p Rat) (free : Vec n Bool) (P : Mat c p Rat)
    (Q : Mat m p Rat) (D : Inverse p) (ok : gramCheck X D) :
    EfficiencyResult e X free P Q (predictionBound X free P Q D) := by
  have h := efficiency_sound e _ _ _ _ _ _ (ratio_checks X free P Q D ok)
  simp only [predictionBound, limit, prediction_gradient _ (scaled_symmetric ok), frob_prior,
    pool_gain]
  rw [frob_moment, Rat.mul_comm (pairing _ _)]
  exact h

theorem targetBound_sound (X : Mat n p Rat) (free : Vec n Bool) (P : Mat c p Rat)
    (j : Fin p) (D : Inverse p) (ok : gramCheck X D) :
    EfficiencyResult e X free P (fun _ : Fin 1 => unit j) (targetBound X free P j D) := by
  have h := efficiency_sound e _ _ _ _ _ _ (ratio_checks X free P (fun _ : Fin 1 => unit j) D ok)
  have hv : pairing (fun _ : Fin 1 => unit j) (duals D fun _ : Fin 1 => unit j) =
      tr D.scaled j j := by
    simp only [pairing, total, dot_unit, Rat.add_zero]
    exact (dot_comm _ _).trans (dot_unit j _)
  simp only [targetBound, limit, target_gradient, frob_prior, pool_gain]
  rw [← hv, Rat.mul_comm (pairing _ _)]
  exact h

structure Allocation where
  (n p c m : Nat)
  design : Mat n p Rat
  free : Vec n Bool
  pool : Mat c p Rat
  rows : Mat m p Rat
  bound : Rat

def Allocation.covered (a : Allocation) : Prop :=
  ∀ i, a.free i = true → ∃ x, ∀ j, a.design i j = a.pool x j

instance (a : Allocation) : Decidable a.covered := by unfold Allocation.covered; infer_instance

def readPlan : Read Allocation := do
  let mode ← word
  let _revision ← word
  let n ← count
  let p ← count
  let c ← count
  let design ← vec n (do
    let free ← match ← word with
      | "free" => pure true
      | "fixed" => pure false
      | _ => failure
    return (free, ← vec p rat))
  let pool ← vec c (vec p rat)
  let X := fun i => (design i).2
  let free := fun i => (design i).1
  match mode with
  | "target-efficiency-v1" =>
    let j ← StateT.lift (← word).toNat?
    if h : j < p then return ⟨n, p, c, 1, X, free, pool, fun _ => unit ⟨j, h⟩, ← rat⟩
    else failure
  | "prediction-efficiency-v1" =>
    let m ← count
    return ⟨n, p, c, m, X, free, pool, ← vec m (vec p rat), ← rat⟩
  | _ => failure

def readSensitivity (p : Nat) : Read (Sensitivity p) := do
  return ⟨← readInverse p, ← rat⟩

def judgePlan (a : Allocation) (s : Sensitivity a.p) : Verdict :=
  if a.covered ∧ efficiencyCheck a.design a.free a.pool a.rows s a.bound then .accept else .reject

def PlanResult (a : Allocation) : Prop :=
  Feasible (held (liftM e.cast a.design) a.free) (liftM e.cast a.pool) (units a.free)
    (gram (liftM e.cast a.design)) ∧
  EfficiencyResult e a.design a.free a.pool a.rows a.bound

theorem judgePlan_sound (a : Allocation) (s : Sensitivity a.p) (ok : judgePlan a s = .accept) :
    PlanResult e a := by
  unfold judgePlan at ok
  split at ok
  · rename_i h
    refine ⟨proposal_feasible _ _ _ fun i hi => ?_, efficiency_sound e _ _ _ _ _ _ h.2⟩
    obtain ⟨x, hx⟩ := h.1 i hi
    exact ⟨x, fun j => congrArg e.cast (hx j)⟩
  · contradiction

/-- `cert` repeats the tokens of `raw`, then gives `d`, the scaled inverse and the peak. -/
def verifyPlan (raw cert : String) : Verdict :=
  let a := tokens raw
  let b := tokens cert
  if b.take a.length = a then
    match parse readPlan a with
    | some r =>
      match parse (readSensitivity r.p) (b.drop a.length) with
      | some s => judgePlan r s
      | none => .reject
    | none => .reject
  else .reject

theorem verifyPlan_sound (raw cert : String) (ok : verifyPlan raw cert = .accept) :
    ∃ a, parse readPlan (tokens raw) = some a ∧ PlanResult e a := by
  simp only [verifyPlan] at ok
  split at ok
  · split at ok
    · rename_i a ha
      split at ok
      · exact ⟨a, ha, judgePlan_sound e a _ ok⟩
      · contradiction
    · contradiction
  · contradiction

end Spike.Linear
