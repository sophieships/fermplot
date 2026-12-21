import Gram
import Checker

open Lean.Grind Std
namespace Spike.Linear

variable {n p : Nat} {R : Type} [CommRing R]

structure Threshold where
  side : Side
  value : Rat
  t : Interval

def clears (m t v : Rat) := decide (0 < m ∧ t*t*v < m*m)

def decision (value v : Rat) : Option Threshold → Verdict
  | none => .accept
  | some l =>
    let m := margin l.side l.value value
    if 0 ≤ l.t.lo ∧ l.t.lo ≤ l.t.hi then
      if clears m l.t.hi v then .accept
      else if clears m l.t.lo v then .unresolved
      else .reject
    else .reject

variable [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]
variable (e : Embedding R)

def Above (m t v : R) := 0 < m ∧ t*t*v < m*m

theorem above_iff (m t v r : R) (ht : 0 ≤ t) (hr : 0 ≤ r) (h : r*r = v) :
    Above m t v ↔ t*r < m := by
  have hs : r*r = 1 + (v-1) := by grind
  have one : (0:R) ≤ 1 := le_of_lt OrderedRing.zero_lt_one
  have he : 1 + (v-1) = v := by grind
  simpa only [Above, Strict, he, Semiring.mul_one] using
    sqrt_free m t 1 (v-1) r ht one hr hs

def DecisionResult (value v : R) (out : Verdict) : Option Threshold → Prop
  | none => out = .accept
  | some l =>
    let m := margin l.side (e.cast l.value) value
    let lo := e.cast l.t.lo
    let hi := e.cast l.t.hi
    0 ≤ lo ∧ lo ≤ hi ∧
      match out with
      | .accept => ∀ t, lo ≤ t → t ≤ hi → Above m t v
      | .unresolved => Above m lo v ∧ ¬Above m hi v
      | .reject => False

omit [OrderedRing R] in
private theorem cast_clears (l : Threshold) (y v t : Rat) :
    clears (margin l.side l.value y) t v ↔
    Above (margin l.side (e.cast l.value) (e.cast y)) (e.cast t) (e.cast v) := by
  have lt (x y : Rat) : e.cast x < e.cast y ↔ x < y :=
    ⟨fun h => not_le.mp fun k => (not_le.mpr h) (e.le k), fun h => e.lt h⟩
  simp only [clears, decide_eq_true_eq, Above]
  rw [← lt 0, ← lt (_ * _) (_ * _)]
  cases l.side <;> simp only [margin, e.zero, e.sub, e.mul]

theorem decision_sound (y v : Rat) (l : Option Threshold) (hv : 0 ≤ e.cast v)
    (ok : decision y v l ≠ .reject) : DecisionResult e (e.cast y) (e.cast v) (decision y v l) l := by
  cases l with
  | none => rfl
  | some l =>
    simp only [decision] at ok ⊢
    split at ok
    · rename_i ht
      rw [ite_eq_left ht]
      have hl := e.le ht.1
      rw [e.zero] at hl
      refine ⟨hl, e.le ht.2, ?_⟩
      split at ok
      · rename_i hh
        rw [ite_eq_left hh]
        have top := (cast_clears e l y v l.t.hi).mp hh
        intro t lo hi
        have ht0 := le_trans hl lo
        have sq := le_trans (OrderedRing.mul_le_mul_of_nonneg_left hi ht0)
          (OrderedRing.mul_le_mul_of_nonneg_right hi (le_trans ht0 hi))
        exact ⟨top.1, lt_of_le_of_lt (OrderedRing.mul_le_mul_of_nonneg_right sq hv) top.2⟩
      · rename_i hh
        rw [ite_eq_right hh]
        split at ok
        · rename_i hlo
          rw [ite_eq_left hlo]
          exact ⟨(cast_clears e l y v _).mp hlo, fun g => hh ((cast_clears e l y v _).mpr g)⟩
        · contradiction
    · contradiction

inductive Target where | prediction | effect

def factor (kind : Target) (h : R) :=
  match kind with
  | .prediction => 1+h
  | .effect => h

structure Claim (p : Nat) where
  inv : Inverse p
  b : Vec p Rat
  residual : Rat
  variance : Rat
  h : Rat
  value : Rat

def supported (X : Mat n p Rat) (c : Claim p) : Target → Bool
  | .prediction => decide (∃ i, c.h ≤ leverage c.inv.matrix (X i))
  | .effect => true

def fit (X : Mat n p Rat) (y : Vec n Rat) (kind : Target) (q : Vec p Rat)
    (l : Option Threshold) (c : Claim p) : Verdict :=
  let B := c.inv.matrix
  if 0 < p ∧ p < n ∧ gramCheck X c.inv ∧
    (∀ i, c.b i = beta X B y i) ∧ c.residual = rss X y c.b ∧
    c.variance = c.residual / ((n-p : Nat) : Rat) ∧
    c.h = leverage B q ∧ c.value = dot q c.b ∧
    supported X c kind then
    decision c.value (c.variance * factor kind c.h) l
  else .reject

def FitResult (X : Mat n p Rat) (y : Vec n Rat) (kind : Target) (q : Vec p Rat)
    (l : Option Threshold) (c : Claim p) (out : Verdict) : Prop :=
  let A := liftM e.cast X
  let Y := liftV e.cast y
  let B := liftM e.cast c.inv.matrix
  let b := liftV e.cast c.b
  let Q := liftV e.cast q
  0 < p ∧ p < n ∧ 0 < c.inv.d ∧ RightInverse A B ∧
    (∀ u v, mv A u = mv A v → u = v) ∧ b = beta A B Y ∧
    (∀ z, rss A Y b ≤ rss A Y z ∧ (rss A Y z = rss A Y b → z = b)) ∧
    e.cast c.residual = rss A Y b ∧
    e.cast c.variance * e.cast ((n-p : Nat) : Rat) = rss A Y b ∧
    e.cast c.h = leverage B Q ∧ e.cast c.value = dot Q b ∧
    (kind = .prediction → ∃ i, e.cast c.h ≤ leverage B (A i)) ∧
    DecisionResult e (e.cast c.value) (e.cast c.variance * factor kind (e.cast c.h)) out l

omit [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R] in
theorem cast_leverage (B : Mat p p Rat) (q : Vec p Rat) :
    e.cast (leverage B q) = leverage (liftM e.cast B) (liftV e.cast q) := by
  rw [leverage, cast_dot, cast_mv]
  rfl

theorem fit_sound (X : Mat n p Rat) (y : Vec n Rat) (kind : Target) (q : Vec p Rat)
    (l : Option Threshold) (c : Claim p) (ok : fit X y kind q l c ≠ .reject) :
    FitResult e X y kind q l c (fit X y kind q l c) := by
  simp only [fit] at ok ⊢
  split at ok
  · rename_i all
    rw [ite_eq_left all]
    obtain ⟨hp, hn, check, hb, hr, hv, hh, hy, hs⟩ := all
    have inv := gram_sound e X c.inv check
    have hd := (_root_.of_decide_eq_true (show gramCheck X c.inv from check)).1
    have b : liftV e.cast c.b =
        beta (liftM e.cast X) (liftM e.cast c.inv.matrix) (liftV e.cast y) := by
      rw [funext hb, beta, cast_mv, cast_mv]
      rfl
    have r : e.cast c.residual = rss (liftM e.cast X) (liftV e.cast y) (liftV e.cast c.b) := by
      rw [hr, rss, cast_dot, cast_diff, cast_mv]
      rfl
    have df : 0 < ((n-p : Nat) : Rat) := Rat.natCast_pos.mpr (by omega)
    have variance : 0 ≤ c.variance := by
      rw [hv, hr]
      apply Rat.le_of_mul_le_mul_right _ df
      rw [Rat.zero_mul, Rat.div_mul_cancel (Rat.ne_of_gt df)]
      exact (squares _).1
    have lev : 0 ≤ c.h := by
      have ratInv : RightInverse X c.inv.matrix := gram_sound rationals X c.inv check
      rw [hh, leverage_identity ratInv]
      exact (squares _).1
    have pos : 0 ≤ factor kind c.h := by cases kind <;> simp only [factor] <;> grind
    refine ⟨hp, hn, hd, inv, fun _ _ => injective inv, b, ?_, r, ?_, ?_, ?_, ?_, ?_⟩
    · rw [b]
      exact least_squares inv _
    · rw [← e.mul, hv, Rat.div_mul_cancel (Rat.ne_of_gt df), r]
    · rw [hh, cast_leverage]
    · rw [hy, cast_dot]
    · rintro rfl
      simp only [supported, decide_eq_true_eq] at hs
      obtain ⟨i, hi⟩ := hs
      exact ⟨i, le_trans (e.le hi) (le_of_eq (cast_leverage e _ _))⟩
    · have h := e.le (Rat.mul_nonneg variance pos)
      rw [e.zero] at h
      have result := decision_sound e _ _ _ h ok
      rw [e.mul] at result
      cases kind <;> simpa only [factor, e.add, e.one] using result
  · contradiction

theorem fit_translated (X : Mat n p Rat) (y : Vec n Rat) (q u : Vec p Rat) (kind : Target)
    (l : Threshold) (c : Claim p) (inv : RightInverse X c.inv.matrix) :
    fit X (diff y (mv X u)) kind q (some {l with value := l.value - dot q u})
      {c with b := diff c.b u, value := c.value - dot q u} = fit X y kind q (some l) c := by
  have sub (a b t : Rat) : a - t - (b - t) = a - b := by grind
  have cancel (a b t : Rat) : a - t = b - t ↔ a = b := by grind
  simp only [fit, (translated inv y u).1, rss, mv_diff, dot_comm q, dot_diff _ _ q]
  cases side : l.side <;> cases kind <;>
    simp (config := {unfoldPartialApp := true}) only [decision, margin, side, supported, diff, sub, cancel]

end Spike.Linear
