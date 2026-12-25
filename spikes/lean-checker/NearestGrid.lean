import Binary64

namespace Spike.Linear

-- IEEE 754-2019 section 3.3: an integer significand of at most 53 bits times a power of two.
-- This specification does not use the checker's step, gap or binade functions.
def Encodes64 (m e : Int) (x : Rat) : Prop :=
  m.natAbs < 2^53 ∧ -1074 ≤ e ∧ e ≤ 971 ∧ x = m * (2 : Rat)^e

def Finite64 (x : Rat) : Prop := ∃ m e, Encodes64 m e x

-- Parity belongs to the canonical encoding: normal, or at the smallest exponent.
def Even64 (x : Rat) : Prop :=
  ∃ m e, Encodes64 m e x ∧ (e = -1074 ∨ 2^52 ≤ m.natAbs) ∧ m % 2 = 0

structure RoundsTiesToEven (exact y : Rat) : Prop where
  finite : Finite64 y
  nearest : ∀ z, Finite64 z → (exact - y).abs ≤ (exact - z).abs
  even : ∀ z, Finite64 z → z ≠ y → (exact - z).abs = (exact - y).abs → Even64 y

-- IEEE 754-2019 section 4.3.1: magnitudes from here on round to infinity, not to a finite value.
def overflow64 : Rat := 2^1024 - 2^970

namespace Nearest

private theorem step_eq_zpow (k : Nat) : binary64Step k = (2 : Rat)^((k : Int) - 1074) := by
  rw [binary64Step, Int.sub_eq_add_neg, Rat.zpow_add (by decide), Rat.zpow_natCast,
    Rat.zpow_neg, Rat.div_def]
  rfl

theorem step_pos (k : Nat) : 0 < binary64Step k := by
  rw [step_eq_zpow]
  exact Rat.zpow_pos (by decide)

private theorem step_mul (k : Nat) : binary64Step k = ((2^k : Int) : Rat) * binary64Step 0 := by
  simp only [binary64Step, Rat.div_def, Rat.pow_zero, Rat.one_mul, Rat.intCast_pow]
  rfl

private theorem two_pow_pos (k : Nat) : (0 : Int) < 2^k := Int.pow_pos (by decide)

private theorem grid_gap (M m : Int) (e k : Nat) (hm : m.natAbs < 2^53)
    (hM : e = 0 ∨ 2^52 ≤ M.natAbs) (hlt : m * 2^k < M * 2^e) :
    (if 0 < e ∧ M = 2^52 then 2^e else 2 * 2^e) ≤ 2 * (M * 2^e - m * 2^k) := by
  have hm' : m ≤ 2^53 - 1 := by omega
  rcases Nat.le_total e k with h | h
  · obtain ⟨d, rfl⟩ := Nat.exists_eq_add_of_le h
    have hP := two_pow_pos e
    have e1 : m * 2^(e+d) = (m * 2^d) * 2^e := by rw [Int.pow_add]; grind
    rw [e1] at hlt ⊢
    have h1 : m * 2^d + 1 ≤ M := Int.lt_of_mul_lt_mul_right hlt (Int.le_of_lt hP)
    have h2 := Int.mul_le_mul_of_nonneg_right h1 (Int.le_of_lt hP)
    generalize (2:Int)^e = P at *
    grind
  · rcases Nat.eq_or_lt_of_le h with rfl | h
    · have h1 : m + 1 ≤ M := Int.lt_of_mul_lt_mul_right hlt (Int.le_of_lt (two_pow_pos _))
      have h2 := Int.mul_le_mul_of_nonneg_right h1 (Int.le_of_lt (two_pow_pos k))
      generalize (2:Int)^k = P at *
      grind
    obtain ⟨d, rfl⟩ := Nat.exists_eq_add_of_lt h
    have hP := two_pow_pos k
    have hR : (2:Int)^k ≤ 2^(k+d) := by
      have := Int.mul_le_mul_of_nonneg_left (two_pow_pos d) (Int.le_of_lt hP)
      rw [Int.pow_add]
      omega
    have e1 : (2:Int)^(k+d+1) = 2 * 2^(k+d) := by rw [Int.pow_succ]; grind
    have hmP := Int.mul_le_mul_of_nonneg_right hm' (Int.le_of_lt hP)
    rw [e1] at hlt ⊢
    have hM : 2^52 ≤ M.natAbs := by omega
    generalize (2:Int)^(k+d) = R at *
    generalize (2:Int)^k = P at *
    rcases Int.lt_trichotomy M (2^52) with h1 | rfl | h1
    · have h2 : M ≤ -2^52 := by omega
      have h3 := Int.mul_le_mul_of_nonneg_right h2 (show 0 ≤ R by omega)
      have h4 := Int.mul_le_mul_of_nonneg_right (show -(2^53 - 1) ≤ m by omega) (Int.le_of_lt hP)
      rw [Int.mul_left_comm] at hlt
      generalize m * P = X at *
      generalize M * R = Y at *
      omega
    · rw [ite_eq_left ⟨by omega, rfl⟩]
      generalize m * P = X at *
      omega
    · have h3 := Int.mul_le_mul_of_nonneg_right (show 2^52 + 1 ≤ M from h1) (show 0 ≤ R by omega)
      grind

private theorem grid_cast (m : Int) (k : Nat) :
    (m : Rat) * binary64Step k = ((m * 2^k : Int) : Rat) * binary64Step 0 := by
  rw [step_mul, Rat.intCast_mul, Rat.mul_assoc]

theorem finite_iff (x : Rat) : Finite64 x ↔
    ∃ (m : Int) (k : Nat), k ≤ 2045 ∧ m.natAbs < 2^53 ∧ x = m * binary64Step k := by
  constructor
  · rintro ⟨m, e, hm, h1, h2, rfl⟩
    refine ⟨m, (e + 1074).toNat, by omega, hm, ?_⟩
    rw [step_eq_zpow]
    congr 2
    omega
  · rintro ⟨m, k, hk, hm, rfl⟩
    exact ⟨m, k - 1074, hm, by omega, by omega, by rw [step_eq_zpow]⟩

theorem gap_below (M : Int) (e : Nat) (y : Rat) (hy : Finite64 y)
    (hM : e = 0 ∨ 2^52 ≤ M.natAbs) (hlt : y < M * binary64Step e) :
    binary64GapBelow e M ≤ M * binary64Step e - y := by
  obtain ⟨m, k, -, hm, rfl⟩ := (finite_iff y).1 hy
  have hu := step_pos 0
  rw [grid_cast m, grid_cast M] at hlt
  have h1 := Rat.intCast_lt_intCast.1 (Rat.lt_of_mul_lt_mul_right hlt (Rat.le_of_lt hu))
  have h2 := Rat.intCast_le_intCast.2 (grid_gap M m e k hm hM h1)
  have h3 := Rat.mul_le_mul_of_nonneg_right h2 (Rat.le_of_lt hu)
  rw [grid_cast M, grid_cast m, binary64GapBelow, step_mul e]
  generalize M * 2^e = A at *
  generalize m * 2^k = B at *
  generalize (2:Int)^e = P at *
  split at h3 <;> simp only [Rat.intCast_mul, Rat.intCast_sub] at h3 <;> grind

theorem finite_neg {x : Rat} (h : Finite64 x) : Finite64 (-x) := by
  obtain ⟨m, e, hm, h1, h2, rfl⟩ := h
  exact ⟨-m, e, by omega, h1, h2, by rw [Rat.intCast_neg, Rat.neg_mul]⟩

theorem gap_above (M : Int) (e : Nat) (y : Rat) (hy : Finite64 y)
    (hM : e = 0 ∨ 2^52 ≤ M.natAbs) (hlt : M * binary64Step e < y) :
    binary64GapBelow e (-M) ≤ y - M * binary64Step e := by
  have h := gap_below (-M) e (-y) (finite_neg hy) (by omega)
    (by rw [Rat.intCast_neg, Rat.neg_mul]; grind)
  rw [Rat.intCast_neg, Rat.neg_mul] at h
  grind

theorem abs_cases (x : Rat) : 0 ≤ x ∧ x.abs = x ∨ x < 0 ∧ x.abs = -x := by
  rcases Rat.le_total (a := 0) (b := x) with h | h
  · exact .inl ⟨h, Rat.abs_of_nonneg h⟩
  · have := Rat.abs_of_nonpos h
    grind

-- No finite value lies strictly between adjacent multiples of the step of their binade.
theorem grid_split (f : Int) (e : Nat) (z : Rat) (hz : Finite64 z)
    (hf : e = 0 ∨ 2^52 ≤ f ∨ f < -2^52) :
    z ≤ f * binary64Step e ∨ f * binary64Step e + binary64Step e ≤ z := by
  by_cases h : f < -2^52
  · have h1 := gap_below (f + 1) e z hz (by omega)
    rw [binary64GapBelow, ite_eq_right (by omega), Rat.intCast_add, Rat.intCast_one] at h1
    grind
  · have h1 := gap_above f e z hz (by omega)
    rw [binary64GapBelow, ite_eq_right (by omega)] at h1
    grind

theorem even_iff (x : Rat) : Even64 x ↔
    ∃ (m : Int) (k : Nat), k ≤ 2045 ∧ m.natAbs < 2^53 ∧ (k = 0 ∨ 2^52 ≤ m.natAbs) ∧
      m % 2 = 0 ∧ x = m * binary64Step k := by
  constructor
  · rintro ⟨m, e, ⟨hm, h1, h2, rfl⟩, hc, h0⟩
    refine ⟨m, (e + 1074).toNat, by omega, hm, by omega, h0, ?_⟩
    rw [step_eq_zpow]
    congr 2
    omega
  · rintro ⟨m, k, hk, hm, hc, h0, rfl⟩
    exact ⟨m, k - 1074, ⟨hm, by omega, by omega, by rw [step_eq_zpow]⟩, by omega, h0⟩

private theorem even_neg {x : Rat} (h : Even64 x) : Even64 (-x) := by
  obtain ⟨m, e, ⟨hm, h1, h2, rfl⟩, hc, h0⟩ := h
  exact ⟨-m, e, ⟨by omega, h1, h2, by rw [Rat.intCast_neg, Rat.neg_mul]⟩, by omega, by omega⟩

theorem canonical (y : Rat) (hy : Finite64 y) :
    ∃ (M : Int) (e : Nat), e ≤ 2045 ∧ M.natAbs < 2^53 ∧ (e = 0 ∨ 2^52 ≤ M.natAbs) ∧
      y = M * binary64Step e := by
  obtain ⟨m, k, hk, hm, rfl⟩ := (finite_iff y).1 hy
  induction k generalizing m with
  | zero => exact ⟨m, 0, hk, hm, .inl rfl, rfl⟩
  | succ k ih =>
    by_cases h : 2^52 ≤ m.natAbs
    · exact ⟨m, k + 1, hk, hm, .inr h, rfl⟩
    · have e1 : (m : Rat) * binary64Step (k + 1) = ((2 * m : Int) : Rat) * binary64Step k := by
        rw [grid_cast, grid_cast (2 * m), Int.pow_succ]
        congr 2
        grind
      rw [e1]
      exact ih (2 * m) (by omega) (by omega) (by rw [← e1]; exact hy)

private theorem parity_of_le (M m : Int) (e k : Nat) (hek : e ≤ k) (hM : M.natAbs < 2^53)
    (hc : k = 0 ∨ 2^52 ≤ m.natAbs) (h : M * 2^e = m * 2^k) : M % 2 = m % 2 := by
  obtain ⟨d, rfl⟩ := Nat.exists_eq_add_of_le hek
  have h1 : M = m * 2^d := by
    refine Int.eq_of_mul_eq_mul_right (Int.ne_of_gt (two_pow_pos e)) ?_
    rw [h, Int.pow_add]
    grind
  cases d with
  | zero => omega
  | succ d =>
    have h2 := congrArg Int.natAbs h1
    rw [Int.natAbs_mul, Int.natAbs_pow, show Int.natAbs 2 = 2 from rfl, Nat.pow_succ] at h2
    have h3 : 2^52 ≤ m.natAbs := by omega
    have h4 := Nat.mul_le_mul h3 (Nat.two_pow_pos d)
    have : m.natAbs * (2^d * 2) = m.natAbs * 2^d * 2 := by grind
    omega

theorem even_significand (M : Int) (e : Nat) (hM : M.natAbs < 2^53)
    (hc : e = 0 ∨ 2^52 ≤ M.natAbs) (h : Even64 (M * binary64Step e)) : M % 2 = 0 := by
  obtain ⟨m, k, -, hm, hc', h0, h1⟩ := (even_iff _).1 h
  rw [grid_cast, grid_cast m] at h1
  have h2 := congrArg (· * (binary64Step 0)⁻¹) h1
  simp only [Rat.mul_assoc, Rat.mul_inv_cancel _ (Rat.ne_of_gt (step_pos 0)), Rat.mul_one] at h2
  have h2 := Rat.intCast_inj.1 h2
  rcases Nat.le_total e k with hek | hek
  · rw [parity_of_le M m e k hek hM hc' h2, h0]
  · rw [← parity_of_le m M k e hek hm hc h2.symm, h0]

theorem step_succ (e : Nat) : binary64Step (e + 1) = 2 * binary64Step e := by
  rw [step_mul, step_mul e, Int.pow_succ]
  simp only [Rat.intCast_mul]
  grind

theorem grid_finite (M : Int) (e : Nat) (he : e ≤ 2045) (hM : M.natAbs ≤ 2^53)
    (hne : e = 2045 → M.natAbs ≠ 2^53) : Finite64 (M * binary64Step e) := by
  by_cases h : M.natAbs = 2^53
  · obtain ⟨c, rfl⟩ : ∃ c, M = 2 * c := ⟨M / 2, by omega⟩
    refine (finite_iff _).2 ⟨c, e + 1, by omega, by omega, ?_⟩
    rw [step_succ, Rat.intCast_mul, Rat.intCast_ofNat]
    grind
  · exact (finite_iff _).2 ⟨M, e, he, by omega, rfl⟩

theorem pred_exists (M : Int) (e : Nat) (he : e ≤ 2045) (hM : M.natAbs < 2^53)
    (hne : ¬ (e = 2045 ∧ M = -(2^53 - 1))) :
    Finite64 (M * binary64Step e - binary64GapBelow e M) := by
  rw [binary64GapBelow]
  split
  · next h =>
    obtain ⟨h1, rfl⟩ := h
    obtain ⟨d, rfl⟩ := Nat.exists_eq_add_of_lt h1
    rw [Nat.zero_add]
    refine (finite_iff _).2 ⟨2^53 - 1, d, by omega, by omega, ?_⟩
    rw [step_succ, show (((2:Int)^52 : Int) : Rat) = 4503599627370496 from rfl,
      show (((2:Int)^53 - 1 : Int) : Rat) = 9007199254740991 from rfl]
    grind
  · have h := grid_finite (M - 1) e he (by omega) (by omega)
    rw [Rat.intCast_sub, Rat.intCast_one] at h
    rwa [show M * binary64Step e - binary64Step e = (M - 1) * binary64Step e by grind]

theorem gap_pos (e : Nat) (M : Int) : 0 < binary64GapBelow e M := by
  have := step_pos e
  rw [binary64GapBelow]
  split <;> grind

theorem step_mono {e k : Nat} (h : e ≤ k) : binary64Step e ≤ binary64Step k := by
  induction h with
  | refl => exact Rat.le_refl
  | step _ ih =>
    rw [step_succ]
    have := step_pos e
    grind

theorem finite_le {z : Rat} (hz : Finite64 z) : z ≤ 9007199254740991 * binary64Step 2045 := by
  obtain ⟨m, k, hk, hm, rfl⟩ := (finite_iff z).1 hz
  have h1 : (m : Rat) ≤ 9007199254740991 :=
    Rat.intCast_le_intCast.2 (show m ≤ 9007199254740991 by omega)
  exact Rat.le_trans (Rat.mul_le_mul_of_nonneg_right h1 (Rat.le_of_lt (step_pos k)))
    (Rat.mul_le_mul_of_nonneg_left (step_mono hk) (by decide))

theorem overflow64_eq : overflow64 = 18014398509481983 / 2 * binary64Step 2045 := by
  rw [step_eq_zpow, show ((2045 : Nat) : Int) - 1074 = ((970 + 1 : Nat) : Int) from rfl,
    Rat.zpow_natCast, Rat.pow_succ, overflow64, show 1024 = 970 + 54 from rfl,
    Lean.Grind.Semiring.pow_add, show (2:Rat)^54 = 18014398509481984 from by decide]
  grind

end Nearest

open Nearest

private theorem grid_between (M m : Int) (k d : Nat) (hm : m.natAbs < 2^53) (h0 : m % 2 = 0)
    (hM : M.natAbs < 2^53) (hc : k + d = 0 ∨ 2^52 ≤ M.natAbs) (hM0 : M % 2 = 0)
    (hlt : m < M * 2^d) :
    ∃ (z : Int) (j : Nat), j ≤ d ∧ z.natAbs < 2^53 ∧ m < z * 2^j ∧ z * 2^j < M * 2^d := by
  cases d with
  | zero => exact ⟨M - 1, 0, by omega, by omega, by omega, by omega⟩
  | succ d =>
    have hR := two_pow_pos d
    have e1 : (2:Int)^(d+1) = 2 * 2^d := by rw [Int.pow_succ]; grind
    have hc : 2^52 ≤ M.natAbs := by omega
    by_cases h : M = 2^52
    · subst h
      refine ⟨2^53 - 1, d, by omega, by omega, ?_, ?_⟩ <;> omega
    · refine ⟨M - 1, d + 1, by omega, by omega, ?_, ?_⟩ <;> rw [e1] at hlt ⊢
      · rcases Int.lt_or_le M 0 with hs | hs
        · have h3 := Int.mul_le_mul_of_nonneg_right (show M ≤ -2^52 by omega) (Int.le_of_lt hR)
          rw [Int.mul_left_comm] at hlt
          omega
        · have h3 := Int.mul_le_mul_of_nonneg_right (show 2^52 ≤ M - 1 by omega) (Int.le_of_lt hR)
          rw [Int.mul_left_comm]
          omega
      · exact Int.mul_lt_mul_of_pos_right (by omega) (by omega)

private theorem between_of_le (M m : Int) (e k : Nat) (hke : k ≤ e) (he : e ≤ 2045)
    (hm : m.natAbs < 2^53) (h0 : m % 2 = 0) (hM : M.natAbs < 2^53)
    (hc : e = 0 ∨ 2^52 ≤ M.natAbs) (hM0 : M % 2 = 0)
    (hlt : m * binary64Step k < M * binary64Step e) :
    ∃ z, Finite64 z ∧ m * binary64Step k < z ∧ z < M * binary64Step e := by
  obtain ⟨d, rfl⟩ := Nat.exists_eq_add_of_le hke
  have hu := step_pos k
  have cast (a : Int) (j : Nat) :
      (a : Rat) * binary64Step (k + j) = ((a * 2^j : Int) : Rat) * binary64Step k := by
    rw [step_mul (k + j), step_mul k, Int.pow_add]
    simp only [Rat.intCast_mul]
    grind
  rw [cast] at hlt ⊢
  have h1 := Rat.intCast_lt_intCast.1 (Rat.lt_of_mul_lt_mul_right hlt (Rat.le_of_lt hu))
  obtain ⟨z, j, hj, hz, h2, h3⟩ := grid_between M m k d hm h0 hM hc hM0 h1
  refine ⟨z * binary64Step (k + j), (finite_iff _).2 ⟨z, k + j, by omega, hz, rfl⟩, ?_, ?_⟩ <;>
    rw [cast] <;> exact Rat.mul_lt_mul_of_pos_right (Rat.intCast_lt_intCast.2 ‹_›) hu

theorem even64_between (a b : Rat) (ha : Even64 a) (hb : Even64 b) (hlt : a < b) :
    ∃ z, Finite64 z ∧ a < z ∧ z < b := by
  obtain ⟨m, k, hk, hm, hc, h0, rfl⟩ := (even_iff a).1 ha
  obtain ⟨M, e, he, hM, hc', hM0, rfl⟩ := (even_iff b).1 hb
  rcases Nat.le_total k e with h | h
  · exact between_of_le M m e k h he hm h0 hM hc' hM0 hlt
  · obtain ⟨z, hz, h1, h2⟩ := between_of_le (-m) (-M) k e h hk (by omega) (by omega) (by omega)
      (by omega) (by omega) (by simp only [Rat.intCast_neg, Rat.neg_mul]; grind)
    simp only [Rat.intCast_neg, Rat.neg_mul] at h1 h2
    exact ⟨-z, finite_neg hz, by grind, by grind⟩

theorem RoundsTiesToEven.unique {exact a b : Rat} (ha : RoundsTiesToEven exact a)
    (hb : RoundsTiesToEven exact b) : a = b := by
  have main : ∀ a b, RoundsTiesToEven exact a → RoundsTiesToEven exact b → ¬ a < b := by
    intro a b ha hb hlt
    have h1 := ha.nearest b hb.finite
    have h2 := hb.nearest a ha.finite
    obtain ⟨z, hz, h3, h4⟩ := even64_between a b
      (ha.even b hb.finite (by grind) (by grind)) (hb.even a ha.finite (by grind) (by grind)) hlt
    have h5 := ha.nearest z hz
    have := abs_cases (exact - a)
    have := abs_cases (exact - b)
    have := abs_cases (exact - z)
    grind
  have := main a b ha hb
  have := main b a hb ha
  grind

theorem RoundsTiesToEven.neg {x y : Rat} (h : RoundsTiesToEven x y) :
    RoundsTiesToEven (-x) (-y) := by
  have e1 (a b : Rat) : (-a - b).abs = (a - -b).abs := by
    rw [← Rat.abs_neg]
    congr 1
    grind
  refine ⟨finite_neg h.finite, fun z hz => ?_, fun z hz hne ht => ?_⟩
  · rw [e1, e1, Rat.neg_neg]
    exact h.nearest _ (finite_neg hz)
  · rw [e1, e1, Rat.neg_neg] at ht
    exact even_neg (h.even _ (finite_neg hz) (by grind) ht)

end Spike.Linear
