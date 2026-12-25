import NearestGrid

namespace Spike.Linear
open Nearest

theorem nearest64_rounds (exact observed : Rat) (ok : nearest64 exact observed) :
    RoundsTiesToEven exact observed := by
  obtain ⟨e, M, he, hm, hM, rfl, h1, h2, h3⟩ := nearest64_sound exact observed ok
  have hx := abs_cases (exact - M * binary64Step e)
  have key : ∀ z, Finite64 z → z ≠ M * binary64Step e →
      (exact - M * binary64Step e).abs ≤ (exact - z).abs ∧
      ((exact - z).abs = (exact - M * binary64Step e).abs → M % 2 = 0) := by
    intro z hz hne
    have hg := gap_below M e z hz hM
    have hg' := gap_above M e z hz hM
    have hz := abs_cases (exact - z)
    grind
  refine ⟨(finite_iff _).2 ⟨M, e, he, hm, rfl⟩, ?_, ?_⟩
  · intro z hz
    by_cases h : z = M * binary64Step e
    · rw [h]; exact Rat.le_refl
    · exact (key z hz h).1
  · intro z hz hne htie
    exact (even_iff _).2 ⟨M, e, he, hm, hM, (key z hz hne).2 htie, rfl⟩

theorem nearest64_unique {exact a b : Rat} (ha : nearest64 exact a) (hb : nearest64 exact b) :
    a = b :=
  (nearest64_rounds exact a ha).unique (nearest64_rounds exact b hb)

private theorem log2_mul_two_pow {n : Nat} (hn : n ≠ 0) (k : Nat) :
    (n * 2^k).log2 = n.log2 + k := by
  induction k with
  | zero => simp
  | succ k ih =>
    have h : n * 2^k ≠ 0 := Nat.mul_ne_zero hn (Nat.ne_of_gt (Nat.two_pow_pos k))
    rw [show n * 2^(k+1) = 2 * (n * 2^k) by rw [Nat.pow_succ]; grind, Nat.log2_two_mul h, ih]
    rfl

private theorem eq_two_pow_of_dvd (n d : Nat) (h : d ∣ 2^n) : ∃ s, d = 2^s := by
  induction n generalizing d with
  | zero => exact ⟨0, Nat.dvd_one.1 h⟩
  | succ n ih =>
    rcases Nat.mod_two_eq_zero_or_one d with h2 | h2
    · obtain ⟨c, rfl⟩ := Nat.dvd_of_mod_eq_zero h2
      rw [Nat.pow_succ, Nat.mul_comm] at h
      obtain ⟨s, rfl⟩ := ih c (Nat.dvd_of_mul_dvd_mul_right (by decide : 0 < 2) h)
      exact ⟨s + 1, by rw [Nat.pow_succ, Nat.mul_comm]⟩
    · refine ih d (Nat.Coprime.dvd_of_dvd_mul_right ?_ (by rwa [← Nat.pow_succ]))
      rw [Nat.coprime_iff_gcd_eq_one, Nat.gcd_comm, Nat.gcd_rec, h2]
      rfl

private theorem num_eq (q : Rat) : (q.num : Rat) = q * q.den := by
  have h : q = q.num / q.den := by rw [← Rat.mkRat_eq_div, Rat.mkRat_self]
  have hd : (q.den : Rat) ≠ 0 := by simp [q.den_nz]
  exact (Rat.div_mul_cancel hd ▸ congrArg (· * (q.den : Rat)) h).symm

private theorem scaled_log2 (N : Int) (n : Nat) (q : Rat) (h : q = N / 2^n) (h0 : q ≠ 0) :
    q.num.natAbs.log2 + n = N.natAbs.log2 + q.den.log2 := by
  have hn : ((2:Rat)^n) ≠ 0 := Rat.ne_of_gt (Rat.pow_pos (by decide))
  have h1 : q * 2^n = N := by rw [h, Rat.div_mul_cancel hn]
  have h3 : ((q.num * 2^n : Int) : Rat) = ((N * q.den : Int) : Rat) := by
    simp only [Rat.intCast_mul, Rat.intCast_pow, Rat.intCast_natCast]
    rw [num_eq, ← h1]
    grind
  have h4 := congrArg Int.natAbs (Rat.intCast_inj.1 h3)
  rw [Int.natAbs_mul, Int.natAbs_mul, Int.natAbs_pow, Int.natAbs_natCast,
    show Int.natAbs 2 = 2 from rfl] at h4
  have h5 : q.den ∣ 2^n :=
    q.reduced.symm.dvd_of_dvd_mul_left ⟨N.natAbs, by
      rw [Nat.mul_comm q.den]; exact h4⟩
  obtain ⟨s, hs⟩ := eq_two_pow_of_dvd n q.den h5
  have hnum : q.num.natAbs ≠ 0 := by simpa using h0
  have hN : N.natAbs ≠ 0 := by
    intro hN
    rw [hN, Nat.zero_mul] at h4
    exact Nat.mul_ne_zero hnum (Nat.ne_of_gt (Nat.two_pow_pos n)) h4
  have h6 := congrArg Nat.log2 h4
  rw [log2_mul_two_pow hnum, hs, log2_mul_two_pow hN] at h6
  rw [h6, hs, Nat.log2_two_pow]

private theorem binade_eq (M : Int) (e : Nat) (hm : M.natAbs < 2^53)
    (hc : e = 0 ∨ 2^52 ≤ M.natAbs) (y : Rat) (hy : y = M * binary64Step e) :
    binade y = e := by
  rw [binade]
  split
  · next h =>
    have h0 : M = 0 := by
      have := step_pos e
      rw [h] at hy
      rcases Rat.mul_eq_zero.1 hy.symm with h | h
      · exact Rat.intCast_eq_zero_iff.1 h
      · grind
    omega
  · next h =>
    have h1 := scaled_log2 (M * 2^e) 1074 y (by
      rw [hy, binary64Step, Rat.intCast_mul, Rat.intCast_pow, Rat.div_def, Rat.div_def,
        Rat.mul_assoc, Rat.intCast_ofNat]) h
    have hM : M.natAbs ≠ 0 := by
      intro h0
      exact h (by rw [hy, Int.natAbs_eq_zero.1 h0]; simp)
    rw [Int.natAbs_mul, Int.natAbs_pow, show Int.natAbs 2 = 2 from rfl, log2_mul_two_pow hM] at h1
    have h2 := (Nat.log2_lt hM).2 hm
    rcases hc with rfl | hc
    · omega
    · have := (Nat.le_log2 hM).2 hc
      omega

private theorem half_gap (x : Rat) (M : Int) (e : Nat) (he : e ≤ 2045) (hM : M.natAbs < 2^53)
    (hc : e = 0 ∨ 2^52 ≤ M.natAbs) (h : RoundsTiesToEven x (M * binary64Step e))
    (hx : -overflow64 < x) :
    M * binary64Step e - x < binary64GapBelow e M / 2 ∨
      M * binary64Step e - x = binary64GapBelow e M / 2 ∧ M % 2 = 0 := by
  have hg := gap_pos e M
  by_cases hne : e = 2045 ∧ M = -(2^53 - 1)
  · obtain ⟨rfl, rfl⟩ := hne
    left
    have := step_pos 2045
    rw [binary64GapBelow, ite_eq_right (by omega),
      show ((-((2:Int)^53 - 1) : Int) : Rat) = -9007199254740991 from rfl]
    rw [overflow64_eq] at hx
    grind
  · have hp := pred_exists M e he hM hne
    have h1 := h.nearest _ hp
    have h2 := h.even _ hp (by grind)
    have h3 := even_significand M e hM hc
    have := abs_cases (x - M * binary64Step e)
    have := abs_cases (x - (M * binary64Step e - binary64GapBelow e M))
    grind

private theorem nearest64_unfold (x y : Rat) (e : Nat) (M : Int)
    (he : binade y = e)
    (hM : (y / binary64Step e).num = M) :
    nearest64 x y = (decide (e ≤ 2045) &&
      (decide (M.natAbs < 2^53 ∧ (e = 0 ∨ 2^52 ≤ M.natAbs) ∧ y = M * binary64Step e) &&
       decide (y - x < binary64GapBelow e M / 2 ∨
        y - x = binary64GapBelow e M / 2 ∧ M % 2 = 0) &&
       decide (x - y < binary64GapBelow e (-M) / 2 ∨
        x - y = binary64GapBelow e (-M) / 2 ∧ M % 2 = 0))) := by
  subst he hM
  rfl

theorem nearest64_complete (x y : Rat) (h : RoundsTiesToEven x y) (hx : x.abs < overflow64) :
    nearest64 x y := by
  obtain ⟨M, e, he, hM, hc, hy⟩ := canonical y h.finite
  have hnum : (y / binary64Step e).num = M := by
    rw [hy, Rat.mul_div_cancel (Rat.ne_of_gt (step_pos e)), Rat.num_intCast]
  have hax := abs_cases x
  have h1 := half_gap x M e he hM hc (hy ▸ h) (by grind)
  have h2 := half_gap (-x) (-M) e he (by omega) (by omega)
    (by rw [Rat.intCast_neg, Rat.neg_mul, ← hy]; exact h.neg) (by grind)
  rw [Rat.intCast_neg, Rat.neg_mul, ← hy] at h2
  rw [← hy] at h1
  rw [nearest64_unfold x y e M (binade_eq M e hM hc y hy) hnum]
  simp only [Bool.and_eq_true, decide_eq_true_eq]
  refine ⟨he, ⟨⟨hM, hc, hy⟩, h1⟩, ?_⟩
  have e2 : -y - -x = x - y := by grind
  rw [e2] at h2
  exact h2.imp id fun h => ⟨h.1, by omega⟩

private theorem below_overflow (x : Rat) (M : Int) (e : Nat) (he : e ≤ 2045)
    (hM : M.natAbs < 2^53) (h : x - M * binary64Step e ≤ binary64GapBelow e (-M) / 2)
    (ht : x - M * binary64Step e = binary64GapBelow e (-M) / 2 → M % 2 = 0) :
    x < overflow64 := by
  have hs := step_pos e
  have hS := step_mono he
  have hg : binary64GapBelow e (-M) ≤ binary64Step e := by
    rw [binary64GapBelow]
    split <;> grind
  rw [overflow64_eq]
  have bound (a : Int) (h : M ≤ a) : M * binary64Step e ≤ a * binary64Step e :=
    Rat.mul_le_mul_of_nonneg_right (Rat.intCast_le_intCast.2 h) (Rat.le_of_lt hs)
  by_cases hm : M = 2^53 - 1
  · subst hm
    rw [show (((2:Int)^53 - 1 : Int) : Rat) = 9007199254740991 from rfl] at h ht
    grind
  · have h1 := bound (2^53 - 2) (by omega)
    rw [show (((2:Int)^53 - 2 : Int) : Rat) = 9007199254740990 from rfl] at h1
    grind

theorem nearest64_range (x y : Rat) (ok : nearest64 x y) : x.abs < overflow64 := by
  obtain ⟨e, M, he, hm, hM, rfl, h1, h2, h3⟩ := nearest64_sound x y ok
  have h4 := below_overflow x M e he hm h2 fun h => h3 (.inr h)
  have h5 := below_overflow (-x) (-M) e he (by omega)
    (by rw [Rat.intCast_neg, Rat.neg_mul, Int.neg_neg]; grind)
    (by rw [Rat.intCast_neg, Rat.neg_mul, Int.neg_neg]
        intro h
        have := h3 (.inl (by grind))
        omega)
  have := abs_cases x
  grind

theorem nearest64_iff (x y : Rat) :
    nearest64 x y ↔ RoundsTiesToEven x y ∧ x.abs < overflow64 :=
  ⟨fun ok => ⟨nearest64_rounds x y ok, nearest64_range x y ok⟩,
    fun h => nearest64_complete x y h.1 h.2⟩

private theorem abs_mul_den (q : Rat) : q.abs * q.den = q.num.natAbs := by
  rw [← Rat.intCast_natCast q.num.natAbs]
  rcases abs_cases q with ⟨h, h1⟩ | ⟨h, h1⟩
  · rw [h1, Int.natAbs_of_nonneg (Rat.num_nonneg.2 h), num_eq]
  · have h2 : ¬ 0 ≤ q.num := fun h0 => Rat.not_lt.2 (Rat.num_nonneg.1 h0) h
    rw [h1, show (q.num.natAbs : Int) = -q.num by omega, Rat.intCast_neg, num_eq, Rat.neg_mul]

private theorem cross_lt {N D a b p q : Nat} (hN : N < 2^a) (hD : 2^b ≤ D) (h : a + p ≤ q + b) :
    N * 2^p < 2^q * D :=
  calc N * 2^p < 2^a * 2^p := Nat.mul_lt_mul_of_pos_right hN (Nat.two_pow_pos p)
    _ = 2^(a + p) := (Nat.pow_add ..).symm
    _ ≤ 2^(q + b) := Nat.pow_le_pow_right (by decide) h
    _ = 2^q * 2^b := Nat.pow_add ..
    _ ≤ 2^q * D := Nat.mul_le_mul_left _ hD

private theorem scaled_abs (q : Rat) (c e K : Nat) :
    0 < (q.den : Rat) * 2^K ∧ q.abs * (q.den * 2^K) = ((q.num.natAbs * 2^K : Nat) : Rat) ∧
      (2 : Rat)^c * (2^e / 2^K) * ((q.den : Rat) * 2^K) = ((2^(c + e) * q.den : Nat) : Rat) := by
  have hK : (0 : Rat) < 2^K := Rat.pow_pos (by decide)
  have h1 : (2 : Rat)^e / 2^K * 2^K = 2^e := Rat.div_mul_cancel (Rat.ne_of_gt hK)
  have h2 (n : Nat) : ((2^n : Nat) : Rat) = 2^n := Rat.natCast_pow 2 n
  refine ⟨Rat.mul_pos (Rat.natCast_pos.2 q.den_pos) hK, ?_, ?_⟩
  · rw [← Rat.mul_assoc, abs_mul_den, Rat.natCast_mul, h2]
  · rw [Rat.natCast_mul, h2, Lean.Grind.Semiring.pow_add, ← h1]
    grind

private theorem abs_lt_dyadic (q : Rat) (c e K : Nat)
    (h : q.num.natAbs.log2 + 1 + K ≤ c + e + q.den.log2) : q.abs < 2^c * (2^e / 2^K) := by
  obtain ⟨h1, h2, h3⟩ := scaled_abs q c e K
  refine Rat.lt_of_mul_lt_mul_right (c := q.den * 2^K) ?_ (Rat.le_of_lt h1)
  rw [h2, h3]
  exact Rat.natCast_lt_natCast.2 (cross_lt Nat.lt_log2_self (Nat.log2_self_le q.den_nz) h)

private theorem dyadic_le_abs (q : Rat) (c e K : Nat) (h0 : q ≠ 0)
    (h : q.den.log2 + 1 + (c + e) ≤ K + q.num.natAbs.log2) : 2^c * (2^e / 2^K) ≤ q.abs := by
  obtain ⟨h1, h2, h3⟩ := scaled_abs q c e K
  refine Rat.le_of_mul_le_mul_right (c := q.den * 2^K) ?_ h1
  rw [h2, h3, Nat.mul_comm, Nat.mul_comm q.num.natAbs]
  exact Rat.natCast_le_natCast.2 (Nat.le_of_lt
    (cross_lt Nat.lt_log2_self (Nat.log2_self_le (by simpa using h0)) h))

private theorem abs_lt_of_binade_le (q : Rat) (e : Nat) (h : binade q ≤ e) :
    q.abs < 2^53 * binary64Step e := by
  rw [binade] at h
  split at h
  · next h0 =>
    rw [h0, Rat.abs_zero]
    exact Rat.mul_pos (by decide) (step_pos e)
  · exact abs_lt_dyadic q 53 e 1074 (by omega)

private theorem le_abs_of_lt_binade (q : Rat) (e : Nat) (h : e < binade q) :
    2^52 * binary64Step e ≤ q.abs := by
  rw [binade] at h
  split at h
  · omega
  · next h0 => exact dyadic_le_abs q 52 e 1074 h0 (by omega)

theorem exactBinade_spec (q : Rat) (hq : q.abs < overflow64) :
    exactBinade q ≤ 2045 ∧ q.abs < 9007199254740992 * binary64Step (exactBinade q) ∧
      (exactBinade q = 0 ∨ 4503599627370496 * binary64Step (exactBinade q) ≤ q.abs) := by
  have h53 : (2 : Rat)^53 = 9007199254740992 := by decide
  have h52 : (2 : Rat)^52 = 4503599627370496 := by decide
  rw [exactBinade, h52]
  dsimp only
  generalize he : min 2045 (binade q) = e
  split
  · next h =>
    cases e with
    | zero =>
      have := step_pos 0
      exact ⟨by omega, by grind, .inl rfl⟩
    | succ k =>
      have hl := le_abs_of_lt_binade q k (by omega)
      rw [step_succ] at h
      rw [h52] at hl
      exact ⟨by omega, by rw [Nat.add_sub_cancel]; grind, .inr hl⟩
  · next h =>
    refine ⟨by omega, ?_, .inr (Rat.not_lt.1 h)⟩
    by_cases hn : binade q ≤ e
    · exact h53 ▸ abs_lt_of_binade_le q e hn
    · obtain rfl : e = 2045 := by omega
      have := step_pos 2045
      rw [overflow64_eq] at hq
      grind

private theorem exists_rounded (x : Rat) (h0 : 0 ≤ x) (hx : x < overflow64) :
    ∃ y, RoundsTiesToEven x y := by
  obtain ⟨he, h1, h2⟩ := exactBinade_spec x (by rwa [Rat.abs_of_nonneg h0])
  rw [Rat.abs_of_nonneg h0] at h1 h2
  rw [overflow64_eq] at hx
  generalize exactBinade x = e at *
  have hs := step_pos e
  have hq : x / binary64Step e * binary64Step e = x := Rat.div_mul_cancel (Rat.ne_of_gt hs)
  generalize x / binary64Step e = q at hq
  subst hq
  have hq0 : 0 ≤ q := Rat.le_of_mul_le_mul_right (by rwa [Rat.zero_mul]) hs
  have hq1 : q < ((2^53 : Int) : Rat) := Rat.lt_of_mul_lt_mul_right h1 (Rat.le_of_lt hs)
  have hf := Rat.floor_le q
  have hf' := Rat.lt_floor_add_one q
  have hf0 : 0 ≤ q.floor := Rat.le_floor_iff.2 hq0
  have hf1 : q.floor < 2^53 := Rat.floor_lt_iff.2 hq1
  have hc : e = 0 ∨ 2^52 ≤ q.floor := h2.imp id fun h =>
    Rat.le_floor_iff.2 (Rat.le_of_mul_le_mul_right h hs)
  generalize q.floor = f at *
  have hlo := Rat.mul_le_mul_of_nonneg_right hf (Rat.le_of_lt hs)
  have hhi := Rat.mul_lt_mul_of_pos_right hf' hs
  rw [Rat.intCast_add, Rat.intCast_one, Rat.add_mul, Rat.one_mul] at hhi
  have hfin : Finite64 (f * binary64Step e) := (finite_iff _).2 ⟨f, e, he, by omega, rfl⟩
  have split (z : Rat) (hz : Finite64 z) := grid_split f e z hz (by omega)
  by_cases hd : q * binary64Step e - f * binary64Step e < binary64Step e / 2 ∨
      q * binary64Step e - f * binary64Step e = binary64Step e / 2 ∧ f % 2 = 0
  · refine ⟨f * binary64Step e, hfin, fun z hz => ?_, fun z hz hne ht => ?_⟩
    · have := split z hz
      have := abs_cases (q * binary64Step e - f * binary64Step e)
      have := abs_cases (q * binary64Step e - z)
      grind
    · refine (even_iff _).2 ⟨f, e, he, by omega, by omega, ?_, rfl⟩
      have := split z hz
      have := abs_cases (q * binary64Step e - f * binary64Step e)
      have := abs_cases (q * binary64Step e - z)
      grind
  · have hup : Finite64 (f * binary64Step e + binary64Step e) ∧
        (f % 2 = 1 → Even64 (f * binary64Step e + binary64Step e)) := by
      by_cases ht : f = 2^53 - 1
      · subst ht
        rw [show (((2:Int)^53 - 1 : Int) : Rat) = 9007199254740991 from rfl] at *
        have he' : e ≠ 2045 := by
          rintro rfl
          grind
        have h3 : 9007199254740991 * binary64Step e + binary64Step e =
            ((2^52 : Int) : Rat) * binary64Step (e + 1) := by
          rw [step_succ, show (((2:Int)^52 : Int) : Rat) = 4503599627370496 from rfl]
          grind
        rw [h3]
        exact ⟨(finite_iff _).2 ⟨2^52, e + 1, by omega, by omega, rfl⟩,
          fun _ => (even_iff _).2 ⟨2^52, e + 1, by omega, by omega, by omega, by omega, rfl⟩⟩
      · have h3 : f * binary64Step e + binary64Step e =
            ((f + 1 : Int) : Rat) * binary64Step e := by
          rw [Rat.intCast_add, Rat.intCast_one, Rat.add_mul, Rat.one_mul]
        rw [h3]
        exact ⟨(finite_iff _).2 ⟨f + 1, e, he, by omega, rfl⟩,
          fun _ => (even_iff _).2 ⟨f + 1, e, he, by omega, by omega, by omega, rfl⟩⟩
    refine ⟨f * binary64Step e + binary64Step e, hup.1, fun z hz => ?_, fun z hz hne ht => ?_⟩
    · have := split z hz
      have := abs_cases (q * binary64Step e - (f * binary64Step e + binary64Step e))
      have := abs_cases (q * binary64Step e - z)
      grind
    · refine hup.2 ?_
      have := split z hz
      have := abs_cases (q * binary64Step e - (f * binary64Step e + binary64Step e))
      have := abs_cases (q * binary64Step e - z)
      grind

theorem nearest64_exists (x : Rat) (hx : x.abs < overflow64) : ∃ y, nearest64 x y := by
  have := abs_cases x
  rcases Rat.le_total (a := 0) (b := x) with h | h
  · obtain ⟨y, hy⟩ := exists_rounded x h (by grind)
    exact ⟨y, nearest64_complete x y hy hx⟩
  · obtain ⟨y, hy⟩ := exists_rounded (-x) (by grind) (by grind)
    exact ⟨-y, nearest64_complete x (-y) (by simpa using hy.neg) hx⟩

end Spike.Linear
