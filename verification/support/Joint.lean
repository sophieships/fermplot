import Linear

open Lean.Grind Std
namespace Support.Joint

structure Affine (n : Nat) (R : Type) where
  base : R
  coeff : Vec n R

inductive Witness (n : Nat) (R : Type) where
  | yes (point : Vec n R)
  | no (a b : R)

section Certificates
variable {n : Nat} {R : Type}

def Witness.answer : Witness n R → Bool
  | .yes _ => true
  | .no .. => false

variable [Field R]

def Affine.eval (f : Affine n R) (x : Vec n R) := f.base + dot f.coeff x

def weighted (f g : Affine n R) (a b : R) : Affine n R :=
  ⟨a * f.base + b * g.base, fun i => f.coeff i * a + g.coeff i * b⟩

theorem weighted_eval (f g : Affine n R) (a b : R) (x : Vec n R) :
    (weighted f g a b).eval x = a * f.eval x + b * g.eval x := by
  simp only [Affine.eval, weighted, dot_add, dot_scale_left]
  grind

-- This list is needed only to prove existence. The checker visits one maximizing corner.
private def vertices : (k : Nat) → List (Vec k R)
  | 0 => [fun _ => 0]
  | k+1 => (vertices k).flatMap fun v => [Fin.cases 0 v, Fin.cases 1 v]

private theorem mem_vertices (x : Vec n R) (bits : ∀ i, x i = 0 ∨ x i = 1) :
    x ∈ vertices n := by
  induction n with
  | zero =>
    exact List.mem_singleton.mpr (funext fun i => i.elim0)
  | succ n ih =>
    let tail := fun i : Fin n => x i.succ
    rw [vertices, List.mem_flatMap]
    refine ⟨tail, ih tail (fun i => bits i.succ), ?_⟩
    have eq : x = Fin.cases (x 0) tail := by
      funext i
      cases i using Fin.cases <;> rfl
    rw [eq]
    rcases bits 0 with h | h <;> simp [h]

variable [LE R] [LT R]

abbrev InBox (x : Vec n R) := ∀ i, 0 ≤ x i ∧ x i ≤ 1

def Feasible (f g : Affine n R) : Prop :=
  ∃ x, InBox x ∧ 0 < f.eval x ∧ 0 < g.eval x

variable [DecidableLE R]

def Affine.corner (f : Affine n R) : Vec n R :=
  fun i => if 0 ≤ f.coeff i then 1 else 0

def Affine.peak (f : Affine n R) := f.eval f.corner

section Maximum
variable [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

theorem Affine.corner_in_box (f : Affine n R) : InBox f.corner := by
  intro i
  unfold corner
  split <;> grind

theorem Affine.le_peak (f : Affine n R) {x : Vec n R} (hx : InBox x) :
    f.eval x ≤ f.peak := by
  have bound : dot f.coeff x ≤ dot f.coeff f.corner := by
    refine total_mono fun i => ?_
    unfold corner
    split
    · next h => exact OrderedRing.mul_le_mul_of_nonneg_left (hx i).2 h
    · next h => exact OrderedRing.mul_le_mul_of_nonpos_left (hx i).1 (by grind)
  unfold peak eval
  grind

end Maximum

variable [DecidableLT R]

def check (f g : Affine n R) : Witness n R → Bool
  | .yes x => decide (InBox x ∧ 0 < f.eval x ∧ 0 < g.eval x)
  | .no a b => decide (0 ≤ a ∧ 0 ≤ b ∧ (0 < a ∨ 0 < b) ∧ (weighted f g a b).peak ≤ 0)

variable {f g : Affine n R}

theorem yes_sound {x : Vec n R} (ok : check f g (.yes x)) :
    InBox x ∧ 0 < f.eval x ∧ 0 < g.eval x :=
  _root_.of_decide_eq_true ok

variable [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

theorem no_sound {a b : R} (ok : check f g (.no a b)) : ¬ Feasible f g := by
  obtain ⟨ha, hb, strict, cap⟩ := _root_.of_decide_eq_true ok
  rintro ⟨x, box, fx, gx⟩
  have h := le_trans ((weighted f g a b).le_peak box) cap
  rw [weighted_eval] at h
  rcases strict with pos | pos
  · have := OrderedRing.mul_pos pos fx
    have := OrderedRing.mul_nonneg hb (le_of_lt gx)
    grind
  · have := OrderedRing.mul_nonneg ha (le_of_lt fx)
    have := OrderedRing.mul_pos pos gx
    grind

theorem sound {w : Witness n R} (ok : check f g w) : Feasible f g ↔ w.answer := by
  cases w with
  | yes x => exact ⟨fun _ => rfl, fun _ => ⟨x, yes_sound ok⟩⟩
  | no a b => exact ⟨fun h => (no_sound ok h).elim, by simp [Witness.answer]⟩

omit [DecidableLE R] [DecidableLT R] in
private theorem interpolate {x y : Vec n R} (hx : InBox x) (hy : InBox y)
    (fx : 0 < f.eval x) (gx : g.eval x ≤ 0) (fy : f.eval y ≤ 0) (gy : 0 < g.eval y)
    (gap : g.eval x * f.eval y < f.eval x * g.eval y) : Feasible f g := by
  let a := g.eval y - f.eval y
  let b := f.eval x - g.eval x
  have ha : 0 ≤ a := by unfold a; grind
  have hb : 0 ≤ b := by unfold b; grind
  have pos : 0 < a + b := by unfold a b; grind
  have nz : a + b ≠ 0 := by grind
  let z : Vec n R := fun i => (x i * a + y i * b) * (a + b)⁻¹
  have eq (u : Affine n R) :
      u.eval z * (a + b) = u.eval x * a + u.eval y * b := by
    unfold Affine.eval z
    rw [dot_scale, dot_comm, dot_add, dot_scale_left, dot_scale_left, dot_comm x, dot_comm y]
    grind
  refine ⟨z, fun i => ?_, ?_, ?_⟩
  · have := OrderedRing.mul_nonneg (hx i).1 ha
    have := OrderedRing.mul_nonneg (hy i).1 hb
    have := OrderedRing.mul_le_mul_of_nonneg_right (hx i).2 ha
    have := OrderedRing.mul_le_mul_of_nonneg_right (hy i).2 hb
    unfold z
    have scale (c : R) : c * (a + b)⁻¹ * (a + b) = c := by
      rw [Semiring.mul_assoc, Field.inv_mul_cancel nz, Semiring.mul_one]
    rw [← scale_le pos (a := 0), ← scale_le pos (b := 1), scale]
    grind
  · rw [← Field.IsOrdered.mul_lt_mul_iff_of_pos_right pos, eq]
    unfold a b
    grind
  · rw [← Field.IsOrdered.mul_lt_mul_iff_of_pos_right pos, eq]
    unfold a b
    grind

/-- If joint strict positivity fails, a nonnegative pair of multipliers certifies it. -/
theorem no_complete (blocked : ¬ Feasible f g) : ∃ a b, check f g (.no a b) := by
  by_cases h : f.peak ≤ 0
  · refine ⟨1, 0, ?_⟩
    have cap := le_trans (f.le_peak (weighted f g 1 0).corner_in_box) h
    rw [check, decide_eq_true_eq, Affine.peak, weighted_eval]
    grind
  let xs := (vertices n).filter fun x => decide (InBox x ∧ 0 < f.eval x)
  have mem (u : Affine n R) (hu : 0 < f.eval u.corner) : u.corner ∈ xs := by
    apply List.mem_filter.mpr
    refine ⟨mem_vertices _ (fun i => ?_), decide_eq_true ⟨u.corner_in_box, hu⟩⟩
    unfold Affine.corner
    split <;> simp
  -- At the best ratio, the weighted sum is zero. A positive peak would allow interpolation.
  let ratio (x : Vec n R) := g.eval x / f.eval x
  let x := xs.maxOn ratio (List.ne_nil_of_mem (mem f (not_le.mp h)))
  have member : x ∈ xs := List.maxOn_mem
  have ⟨box, fx⟩ := _root_.of_decide_eq_true (List.mem_filter.mp member).2
  have gx : g.eval x ≤ 0 := by
    apply Classical.byContradiction
    exact fun gt => blocked ⟨x, box, fx, not_le.mp gt⟩
  let u := weighted f g (-g.eval x) (f.eval x)
  let y := u.corner
  refine ⟨-g.eval x, f.eval x, ?_⟩
  rw [check, decide_eq_true_eq, Affine.peak, weighted_eval]
  refine ⟨by grind, le_of_lt fx, Or.inr fx, ?_⟩
  change -g.eval x * f.eval y + f.eval x * g.eval y ≤ 0
  by_cases fy : 0 < f.eval y
  · have best : ratio y ≤ ratio x := List.le_apply_maxOn_of_mem (mem u fy)
    have eq (z : Vec n R) (hz : 0 < f.eval z) : ratio z * f.eval z = g.eval z :=
      Field.div_mul_cancel (by grind)
    have scaled := OrderedRing.mul_le_mul_of_nonneg_right best
      (le_of_lt (OrderedRing.mul_pos fx fy))
    rw [← Semiring.mul_assoc, ← Semiring.mul_assoc, eq x fx,
      Semiring.mul_assoc (ratio y), CommSemiring.mul_comm (f.eval x) (f.eval y),
      ← Semiring.mul_assoc, eq y fy] at scaled
    grind
  · have fy := not_lt.mp fy
    have same := OrderedRing.mul_nonneg_of_nonpos_of_nonpos gx fy
    apply Classical.byContradiction
    intro bad
    have gy : 0 < g.eval y := by
      apply Classical.byContradiction
      intro low
      have := OrderedRing.mul_nonpos_of_nonneg_of_nonpos (le_of_lt fx) (not_lt.mp low)
      grind
    exact blocked (interpolate box u.corner_in_box fx gx fy gy (by grind))

theorem complete (f g : Affine n R) : ∃ w, check f g w := by
  rcases Classical.em (Feasible f g) with ⟨x, h⟩ | blocked
  · exact ⟨.yes x, decide_eq_true h⟩
  · obtain ⟨a, b, h⟩ := no_complete blocked
    exact ⟨.no a b, h⟩

end Certificates

attribute [local instance] Ring.intCast

variable (R : Type) [Field R] {n : Nat}

def liftRat (q : Rat) : R := (q.num : R) / ((q.den : Int) : R)

def Affine.lift (f : Affine n Rat) : Affine n R :=
  ⟨liftRat R f.base, fun i => liftRat R (f.coeff i)⟩

private theorem lift_zero : liftRat R 0 = 0 := by
  simp only [liftRat, Rat.num_ofNat, Rat.den_ofNat, Ring.intCast_zero]
  grind

private theorem lift_one : liftRat R 1 = 1 := by
  simp only [liftRat, Rat.num_ofNat, Rat.den_ofNat, Int.natCast_one, Ring.intCast_one]
  grind

variable [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

private theorem den_pos (q : Rat) : 0 < ((q.den : Int) : R) :=
  OrderedRing.pos_intCast_of_pos _ (by have := q.den_pos; omega)

private theorem lift_le (a b : Rat) : liftRat R a ≤ liftRat R b ↔ a ≤ b := by
  rw [← scale_le (den_pos R a), ← scale_le (den_pos R b), Rat.le_iff,
    ← cast_le (R := R)]
  have ha := den_pos R a
  have hb := den_pos R b
  simp only [liftRat, Ring.intCast_mul]
  rw [Field.div_mul_cancel (by grind), Semiring.mul_assoc, CommSemiring.mul_comm
    (((a.den : Int) : R)), ← Semiring.mul_assoc, Field.div_mul_cancel (by grind)]

private theorem lift_mk (a : Int) (b : Nat) (nz : b ≠ 0) :
    liftRat R (mkRat a b) = (a : R) / ((b : Int) : R) := by
  let q := mkRat a b
  have h := (Rat.mkRat_eq_iff q.den_nz nz).mp (Rat.mkRat_self q)
  have eq := congrArg (fun z : Int => (z : R)) h
  simp only [Ring.intCast_mul] at eq
  have hq := den_pos R q
  have hb := OrderedRing.pos_intCast_of_pos (R := R) (b : Int) (by omega)
  change liftRat R q = _
  unfold liftRat
  grind

private theorem lift_add (a b : Rat) : liftRat R (a + b) = liftRat R a + liftRat R b := by
  rw [Rat.add_def', lift_mk R _ _ (Nat.mul_ne_zero a.den_nz b.den_nz)]
  have := den_pos R a
  have := den_pos R b
  simp only [Int.natCast_mul, Ring.intCast_mul, Ring.intCast_add, liftRat]
  grind

private theorem lift_mul (a b : Rat) : liftRat R (a * b) = liftRat R a * liftRat R b := by
  rw [Rat.mul_def', lift_mk R _ _ (Nat.mul_ne_zero a.den_nz b.den_nz)]
  have := den_pos R a
  have := den_pos R b
  simp only [Int.natCast_mul, Ring.intCast_mul, liftRat]
  grind

private theorem lift_eval (f : Affine n Rat) (x : Vec n Rat) :
    liftRat R (f.eval x) = (f.lift R).eval (fun i => liftRat R (x i)) := by
  have lift_dot (y : Vec n Rat) :
      liftRat R (dot y x) = dot (fun i => liftRat R (y i)) (fun i => liftRat R (x i)) := by
    clear f
    induction n with
    | zero => exact lift_zero R
    | succ n ih =>
      have h := ih (fun i => x i.succ) (fun i => y i.succ)
      simp only [dot, total, lift_add, lift_mul] at *
      rw [h]
  rw [Affine.eval, lift_add, lift_dot]
  rfl

/-- Accepted rational certificates decide joint positivity even over all points in R. -/
theorem lift_sound {f g : Affine n Rat} {w : Witness n Rat} (ok : check f g w) :
    Feasible (f.lift R) (g.lift R) ↔ w.answer := by
  classical
  have nonneg (q : Rat) : 0 ≤ liftRat R q ↔ 0 ≤ q := by
    simpa only [lift_zero] using lift_le R 0 q
  have pos (q : Rat) : 0 < liftRat R q ↔ 0 < q := by
    rw [← not_le, ← not_le, ← lift_zero R, lift_le]
  cases w with
  | yes x =>
    obtain ⟨box, fx, gx⟩ := yes_sound ok
    refine ⟨fun _ => rfl, fun _ => ⟨fun i => liftRat R (x i), fun i => ?_, ?_, ?_⟩⟩
    · rw [nonneg, ← lift_one R, lift_le]
      exact box i
    · rw [← lift_eval, pos]
      exact fx
    · rw [← lift_eval, pos]
      exact gx
  | no a b =>
    have peak (u : Affine n Rat) : (u.lift R).peak = liftRat R u.peak := by
      have corner : (u.lift R).corner = fun i => liftRat R (u.corner i) := by
        funext i
        by_cases h : 0 ≤ u.coeff i <;>
          simp only [Affine.corner, Affine.lift, nonneg, h, ↓reduceIte, lift_zero, lift_one]
      rw [Affine.peak, corner, ← lift_eval]
      rfl
    have eq : weighted (f.lift R) (g.lift R) (liftRat R a) (liftRat R b) =
        (weighted f g a b).lift R := by
      simp only [weighted, Affine.lift, lift_add, lift_mul]
    have valid : check (f.lift R) (g.lift R) (.no (liftRat R a) (liftRat R b)) := by
      rw [check, decide_eq_true_eq, eq, peak, nonneg, nonneg, pos, pos, ← lift_zero R, lift_le]
      exact _root_.of_decide_eq_true ok
    exact sound valid

theorem lift_iff (f g : Affine n Rat) : Feasible (f.lift R) (g.lift R) ↔ Feasible f g := by
  obtain ⟨w, ok⟩ := complete f g
  exact (lift_sound R ok).trans (sound ok).symm

end Support.Joint
