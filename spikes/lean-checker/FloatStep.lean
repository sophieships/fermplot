import Nearest
import Linear

namespace Spike.Linear
open Nearest

/-- Unit roundoff `2⁻⁵³`, half of `sys.float_info.epsilon`. -/
def roundoff : Rat := 1 / 9007199254740992

/-- Half the smallest subnormal, `2⁻¹⁰⁷⁵`. -/
def underflow : Rat := binary64Step 0 / 2

/-- `sys.float_info.min`, the smallest normal value `2⁻¹⁰²²`. -/
def smallestNormal : Rat := 4503599627370496 * binary64Step 0

theorem underflow_pos : 0 < underflow := by
  have := step_pos 0
  rw [underflow]
  grind

theorem roundoff_smallestNormal : roundoff * smallestNormal = underflow := by
  simp only [roundoff, smallestNormal, underflow]
  grind

private theorem step_scale (k : Nat) :
    binary64Step k = ((2^k : Int) : Rat) * binary64Step 0 := by
  simp only [binary64Step, Rat.div_def, Rat.pow_zero, Rat.one_mul, Rat.intCast_pow]
  rfl

private theorem finite_grid {z : Rat} (hz : Finite64 z) :
    ∃ K : Int, z = K * binary64Step 0 := by
  obtain ⟨m, k, -, -, rfl⟩ := (finite_iff z).1 hz
  exact ⟨m * 2^k, by rw [step_scale k, Rat.intCast_mul, Rat.mul_assoc]⟩

private theorem gap_le (e : Nat) (M : Int) : binary64GapBelow e M ≤ binary64Step e := by
  have := step_pos e
  rw [binary64GapBelow]
  split <;> grind

private theorem gap_binade {e : Nat} (he : 0 < e) :
    binary64GapBelow e 4503599627370496 = binary64Step e / 2 := by
  rw [binary64GapBelow, ite_eq_left ⟨he, by decide⟩]

/-- One rounding: the error is at most half a subnormal step, or relative with the sharp constant
`u / (1 + u)` of the exact operand. -/
theorem nearest64_error {x y : Rat} (ok : nearest64 x y) :
    (y - x).abs ≤ underflow ∨ 9007199254740993 * (y - x).abs ≤ x.abs := by
  obtain ⟨e, M, -, -, hM, rfl, h1, h2, -⟩ := nearest64_sound x y ok
  have hs := step_pos e
  have g1 := gap_le e M
  have g2 := gap_le e (-M)
  have ha := abs_cases (M * binary64Step e - x)
  have hx := abs_cases x
  rcases Nat.eq_zero_or_pos e with rfl | he
  · left
    rw [underflow]
    grind
  · right
    have scale {a b : Int} (h : a ≤ b) : (a : Rat) * binary64Step e ≤ b * binary64Step e :=
      Rat.mul_le_mul_of_nonneg_right (Rat.intCast_le_intCast.2 h) (Rat.le_of_lt hs)
    have hM : 2^52 ≤ M.natAbs := by omega
    by_cases c1 : M = 4503599627370496
    · subst c1
      rw [gap_binade he] at h1
      rw [Rat.intCast_ofNat] at *
      grind
    by_cases c2 : M = -4503599627370496
    · subst c2
      rw [Int.neg_neg, gap_binade he] at h2
      rw [Rat.intCast_neg, Rat.intCast_ofNat] at *
      grind
    rcases Int.le_total 0 M with h | h
    · have := scale (show 4503599627370497 ≤ M by omega)
      rw [Rat.intCast_ofNat] at this
      grind
    · have := scale (show M ≤ -4503599627370497 by omega)
      rw [Rat.intCast_neg, Rat.intCast_ofNat] at this
      grind

theorem nearest64_finite {x y : Rat} (ok : nearest64 x y) : Finite64 y :=
  (nearest64_rounds x y ok).finite

/-- The standard model with gradual underflow, for a product, square or fused step. -/
theorem nearest64_close {x y : Rat} (ok : nearest64 x y) :
    (y - x).abs ≤ roundoff * x.abs + underflow := by
  have := underflow_pos
  have := Rat.abs_nonneg (x := x)
  have := Rat.abs_nonneg (x := y - x)
  rw [roundoff]
  rcases nearest64_error ok with h | h <;> grind

theorem nearest64_exact {x y : Rat} (ok : nearest64 x y) (hx : Finite64 x) : y = x := by
  have h := (nearest64_rounds x y ok).nearest x hx
  have := abs_cases (x - y)
  have := abs_cases (x - x)
  grind

/-- A sum of two finite values has no underflow term: below the normal range it is exact. -/
theorem nearest64_add {a b y : Rat} (ha : Finite64 a) (hb : Finite64 b)
    (ok : nearest64 (a + b) y) : (y - (a + b)).abs ≤ roundoff * (a + b).abs := by
  have h0 := Rat.abs_nonneg (x := a + b)
  have h1 := Rat.abs_nonneg (x := y - (a + b))
  rw [roundoff]
  rcases nearest64_error ok with h | h
  · obtain ⟨K, hK⟩ := finite_grid ha
    obtain ⟨L, hL⟩ := finite_grid hb
    obtain ⟨M, hM⟩ := finite_grid (nearest64_finite ok)
    have hs := step_pos 0
    have hd : y - (a + b) = ((M - (K + L) : Int) : Rat) * binary64Step 0 := by
      rw [Rat.intCast_sub, Rat.intCast_add, Rat.sub_eq_add_neg, Rat.sub_eq_add_neg, Rat.add_mul,
        Rat.neg_mul, Rat.add_mul, ← hK, ← hL, ← hM]
    have hz : M - (K + L) = 0 := by
      rw [underflow, hd] at h
      have hc := abs_cases (((M - (K + L) : Int) : Rat) * binary64Step 0)
      have scale {a b : Int} (h : a ≤ b) : (a : Rat) * binary64Step 0 ≤ b * binary64Step 0 :=
        Rat.mul_le_mul_of_nonneg_right (Rat.intCast_le_intCast.2 h) (Rat.le_of_lt hs)
      generalize M - (K + L) = d at *
      rcases Int.lt_trichotomy d 0 with n | n | n
      · have := scale (show d ≤ -1 by omega)
        rw [Rat.intCast_neg, Rat.intCast_one] at this
        grind
      · exact n
      · have := scale (show 1 ≤ d by omega)
        rw [Rat.intCast_one] at this
        grind
    rw [hd, hz, Rat.intCast_zero, Rat.zero_mul, Rat.abs_zero]
    exact Rat.mul_nonneg (by decide +kernel) h0
  · grind

theorem nearest64_sub {a b y : Rat} (ha : Finite64 a) (hb : Finite64 b)
    (ok : nearest64 (a - b) y) : (y - (a - b)).abs ≤ roundoff * (a - b).abs := by
  have e := Rat.sub_eq_add_neg a b
  rw [e] at ok ⊢
  exact nearest64_add ha (finite_neg hb) ok

/-- A reduction in any order. `fused` adds one exact term in a single rounding, as fused
multiply-add does. `zero` is an accumulator that starts at zero. -/
inductive Reduction (p : Nat) where
  | zero
  | term (j : Fin p)
  | fused (t : Reduction p) (j : Fin p)
  | add (l r : Reduction p)

namespace Reduction
variable {p : Nat}

def leaves : Reduction p → List (Fin p)
  | zero => []
  | term j => [j]
  | fused t j => j :: t.leaves
  | add l r => l.leaves ++ r.leaves

/-- Every column enters exactly once. -/
def Covers (t : Reduction p) : Prop := t.leaves.Perm (List.finRange p)

/-- `t` reduces to `v` in binary64 without overflow. `exact` holds the terms before rounding and
`rounded` the terms after it. -/
inductive Runs (exact rounded : Vec p Rat) : Reduction p → Rat → Prop where
  | zero : Runs exact rounded zero 0
  | term (j) : Runs exact rounded (term j) (rounded j)
  | fused {t a v} (j) : Runs exact rounded t a → nearest64 (a + exact j) v →
      Runs exact rounded (fused t j) v
  | add {l r a b v} : Runs exact rounded l a → Runs exact rounded r b → nearest64 (a + b) v →
      Runs exact rounded (add l r) v

end Reduction
open Reduction

/-- Each term is stored after at most one rounding. -/
def Rounded {p : Nat} (exact rounded : Vec p Rat) : Prop :=
  ∀ j, Finite64 (rounded j) ∧ (rounded j - exact j).abs ≤ roundoff * (exact j).abs + underflow

theorem rat_abs_le {x b : Rat} : x.abs ≤ b ↔ -b ≤ x ∧ x ≤ b := by
  have := abs_cases x
  grind

private theorem finite_zero : Finite64 0 := (finite_iff 0).2 ⟨0, 0, by decide, by decide, by simp⟩

/-- `(1 + u)ⁿ`. -/
def growth (n : Nat) : Rat := (1 + roundoff)^n

private theorem growth_succ (n : Nat) : growth (n+1) = growth n + roundoff * growth n := by
  rw [growth, Rat.pow_succ, ← growth]
  grind

private theorem growth_mono {n m : Nat} (h : n ≤ m) : 1 ≤ growth n ∧ growth n ≤ growth m := by
  have pos (k : Nat) : 1 ≤ growth k := by
    induction k with
    | zero => simp [growth]
    | succ k ih => rw [growth_succ, roundoff]; grind
  refine ⟨pos n, ?_⟩
  induction h with
  | refl => exact Rat.le_refl
  | step _ ih => rw [growth_succ]; have := pos ‹_›; rw [roundoff]; grind

def listSum {p : Nat} (f : Vec p Rat) : List (Fin p) → Rat
  | [] => 0
  | j :: l => f j + listSum f l

private theorem listSum_append {p : Nat} (f : Vec p Rat) (l r : List (Fin p)) :
    listSum f (l ++ r) = listSum f l + listSum f r := by
  induction l with
  | nil => simp [listSum, Rat.zero_add]
  | cons j l ih => simp only [List.cons_append, listSum, ih]; grind

private theorem listSum_perm {p : Nat} (f : Vec p Rat) {l r : List (Fin p)} (h : l.Perm r) :
    listSum f l = listSum f r := by
  induction h with
  | nil => rfl
  | cons j _ ih => simp only [listSum, ih]
  | swap => simp only [listSum]; grind
  | trans _ _ h₁ h₂ => exact h₁.trans h₂

private theorem listSum_all {p : Nat} (f : Vec p Rat) : listSum f (List.finRange p) = total f := by
  induction p with
  | zero => rfl
  | succ p ih =>
    have shift (l : List (Fin p)) :
        listSum f (l.map Fin.succ) = listSum (fun i => f i.succ) l := by
      induction l with
      | nil => rfl
      | cons j l ih => simp only [List.map_cons, listSum, ih]
    rw [List.finRange_succ, listSum, shift, ih]
    rfl

private theorem listSum_abs {p : Nat} (f : Vec p Rat) (l : List (Fin p)) :
    (listSum f l).abs ≤ listSum (fun j => (f j).abs) l := by
  induction l with
  | nil => exact Rat.le_refl
  | cons j l ih =>
    simp only [listSum]
    have := abs_cases (f j)
    rw [rat_abs_le] at *
    grind

private theorem mul_le {a b c : Rat} (hc : 0 ≤ c) (h : a ≤ b) : a * c ≤ b * c :=
  Rat.mul_le_mul_of_nonneg_right h hc

/-- One more rounded addition keeps a subtree inside the bound for a larger tree. -/
private theorem lift {n m : Nat} (h : n < m) {A : Rat} (hA : 0 ≤ A) :
    ((growth n - 1) * A + n * underflow * growth n) * (1 + roundoff) + roundoff * A ≤
      (growth m - 1) * A + n * underflow * growth m := by
  have g := (growth_mono (Nat.succ_le_of_lt h)).2
  have h0 : (0 : Rat) ≤ n * underflow :=
    Rat.mul_nonneg Rat.natCast_nonneg (Rat.le_of_lt underflow_pos)
  have h1 := mul_le hA g
  have h2 := mul_le h0 g
  rw [growth_succ] at h1 h2
  grind

/-- Forward error of any reduction, with the exact constants `(1 + u)ⁿ - 1` and `n`. -/
theorem reduction_error {p : Nat} {exact rounded : Vec p Rat} (terms : Rounded exact rounded)
    {t : Reduction p} {v : Rat} (run : Runs exact rounded t v) :
    Finite64 v ∧ (v - listSum exact t.leaves).abs ≤
      (growth t.leaves.length - 1) * listSum (fun j => (exact j).abs) t.leaves +
        t.leaves.length * underflow * growth t.leaves.length := by
  have hu := underflow_pos
  have empty {t : Reduction p} {v : Rat} (run : Runs exact rounded t v) (h : t.leaves = []) :
      v = 0 := by
    induction run with
    | zero => rfl
    | term => simp [leaves] at h
    | fused => simp [leaves] at h
    | add _ _ ok ih₁ ih₂ =>
      simp only [leaves, List.append_eq_nil_iff] at h
      rw [ih₁ h.1, ih₂ h.2, Rat.add_zero] at ok
      exact nearest64_exact ok finite_zero
  induction run with
  | zero => exact ⟨finite_zero, by simp [leaves, listSum]; decide +kernel⟩
  | term j =>
    obtain ⟨h1, h2⟩ := terms j
    refine ⟨h1, ?_⟩
    have g : growth 1 = 1 + roundoff := by simp [growth]
    simp only [leaves, listSum, List.length_cons, List.length_nil, Nat.zero_add, g,
      Rat.add_zero, Rat.natCast_ofNat]
    rw [roundoff] at *
    grind
  | @fused t a v j _ ok ih =>
    obtain ⟨-, ih⟩ := ih
    refine ⟨nearest64_finite ok, ?_⟩
    have h1 := nearest64_close ok
    have hs := listSum_abs exact t.leaves
    have hA := Rat.le_trans Rat.abs_nonneg hs
    have hl := lift (Nat.lt_succ_self t.leaves.length) hA
    have hg := (growth_mono (Nat.le_refl t.leaves.length)).1
    have hj := mul_le (Rat.abs_nonneg (x := exact j)) hg
    have hh := mul_le (Rat.le_of_lt hu) (growth_mono (Nat.le_refl (t.leaves.length + 1))).1
    have ha := abs_cases (a + exact j)
    simp only [leaves, listSum, List.length_cons, Rat.natCast_add, Rat.natCast_ofNat]
    rw [Nat.succ_eq_add_one] at hl
    rw [growth_succ] at *
    generalize growth t.leaves.length = G at *
    generalize listSum (fun j => (exact j).abs) t.leaves = A at *
    generalize (t.leaves.length : Rat) = n at *
    generalize listSum exact t.leaves = s at *
    have := abs_cases (exact j)
    rw [rat_abs_le] at *
    rw [roundoff] at *
    grind
  | @add l r a b v hl hr ok ihl ihr =>
    obtain ⟨fa, ihl⟩ := ihl
    obtain ⟨fb, ihr⟩ := ihr
    refine ⟨nearest64_finite ok, ?_⟩
    rcases Nat.eq_zero_or_pos l.leaves.length with h | hn
    · have h := List.length_eq_zero_iff.1 h
      rw [empty hl h, Rat.zero_add] at ok
      rw [nearest64_exact ok fb]
      simpa [leaves, h] using ihr
    rcases Nat.eq_zero_or_pos r.leaves.length with h | hm
    · have h := List.length_eq_zero_iff.1 h
      rw [empty hr h, Rat.add_zero] at ok
      rw [nearest64_exact ok fa]
      simpa [leaves, h] using ihl
    have h1 := nearest64_add fa fb ok
    have hs := listSum_abs exact l.leaves
    have hs' := listSum_abs exact r.leaves
    have hl := lift (show l.leaves.length < l.leaves.length + r.leaves.length by omega)
      (Rat.le_trans Rat.abs_nonneg hs)
    have hr := lift (show r.leaves.length < l.leaves.length + r.leaves.length by omega)
      (Rat.le_trans Rat.abs_nonneg hs')
    simp only [leaves, listSum_append, List.length_append]
    rw [Rat.natCast_add (l.leaves.length)]
    generalize growth (l.leaves.length + r.leaves.length) = G at *
    generalize (growth l.leaves.length - 1) * _ + _ = E at *
    generalize (growth r.leaves.length - 1) * _ + _ = F at *
    have ha := abs_cases (a + b)
    rw [rat_abs_le] at *
    rw [roundoff] at *
    grind

/-- Error budget for `p` columns whose absolute terms sum to `S`. -/
def budget (p : Nat) (S : Rat) : Rat := (p + 1/1024) * (roundoff * S + underflow)

private theorem growth_le (n : Nat) (h : n ≤ 32) :
    growth n ≤ 1 + n * roundoff + n * (roundoff / 32768) := by
  induction n with
  | zero => simp [growth]; decide +kernel
  | succ n ih =>
    have := ih (by omega)
    have hn : (n : Rat) ≤ 32 := Rat.natCast_le_natCast.2 (show n ≤ 32 by omega)
    rw [growth_succ, Rat.natCast_add, Rat.natCast_ofNat]
    rw [roundoff] at *
    grind

/-- At most 32 columns: every reduction order is within `(p + 1/1024)(u Σ|xⱼ| + 2⁻¹⁰⁷⁵)`. -/
theorem reduction_budget {p : Nat} (hp : p ≤ 32) {exact rounded : Vec p Rat}
    (terms : Rounded exact rounded) {t : Reduction p} (cover : t.Covers) {v : Rat}
    (run : Runs exact rounded t v) :
    Finite64 v ∧ (v - total exact).abs ≤ budget p (total fun j => (exact j).abs) := by
  obtain ⟨hv, h⟩ := reduction_error terms run
  refine ⟨hv, Rat.le_trans (by rwa [listSum_perm _ cover, listSum_all] at h) ?_⟩
  rw [listSum_perm _ cover, listSum_all, cover.length_eq, List.length_finRange]
  have hS := listSum_abs exact (List.finRange p)
  rw [listSum_all, listSum_all] at hS
  have hS := Rat.le_trans Rat.abs_nonneg hS
  have hP : (p : Rat) ≤ 32 := Rat.natCast_le_natCast.2 hp
  have h0 : (0 : Rat) ≤ p := Rat.natCast_nonneg
  have hu := Rat.le_of_lt underflow_pos
  have hg := growth_le p hp
  have h1 := mul_le hS (show growth p - 1 ≤ (p + 1/1024) * roundoff by rw [roundoff] at *; grind)
  have h2 := mul_le (Rat.mul_nonneg h0 hu)
    (show growth p ≤ 1 + 1/32768 by rw [roundoff] at *; grind)
  have h3 := mul_le hu hP
  rw [budget]
  grind

end Spike.Linear
