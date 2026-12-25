import Nearest

namespace Spike.Linear
open Nearest

theorem nearest64_candidates (x y : Rat) (ok : nearest64 x y) :
    y = (x / binary64Step (exactBinade x)).floor * binary64Step (exactBinade x) ∨
    y = (x / binary64Step (exactBinade x)).floor * binary64Step (exactBinade x) +
      binary64Step (exactBinade x) := by
  obtain ⟨hr, hx⟩ := (nearest64_iff x y).1 ok
  obtain ⟨he, h1, h2⟩ := exactBinade_spec x hx
  clear ok hx
  generalize exactBinade x = e at *
  have hs := step_pos e
  have hq : x / binary64Step e * binary64Step e = x := Rat.div_mul_cancel (Rat.ne_of_gt hs)
  generalize x / binary64Step e = q at *
  have hf := Rat.floor_le q
  have hf' := Rat.lt_floor_add_one q
  have hlo := Rat.mul_le_mul_of_nonneg_right hf (Rat.le_of_lt hs)
  have hhi := Rat.mul_lt_mul_of_pos_right hf' hs
  rw [Rat.intCast_add, Rat.intCast_one, Rat.add_mul, Rat.one_mul, hq] at hhi
  rw [hq] at hlo
  have hax := abs_cases x
  have upper (a : Int) (h : x < a * binary64Step e) : q.floor < a :=
    Rat.floor_lt_iff.2 (Rat.lt_of_mul_lt_mul_right (by rwa [hq]) (Rat.le_of_lt hs))
  have lower (a : Int) (h : a * binary64Step e ≤ x) : a ≤ q.floor :=
    Rat.le_floor_iff.2 (Rat.le_of_mul_le_mul_right (by rwa [hq]) hs)
  have hf1 := upper 9007199254740992 (by rw [Rat.intCast_ofNat]; grind)
  have hf2 := lower (-9007199254740992) (by rw [Rat.intCast_neg, Rat.intCast_ofNat]; grind)
  have hc : e = 0 ∨ 4503599627370496 ≤ q.floor ∨ x ≤ -4503599627370496 * binary64Step e := by
    rcases h2 with h2 | h2
    · exact .inl h2
    · rcases hax with ⟨-, h⟩ | ⟨-, h⟩
      · exact .inr (.inl (lower _ (by rw [Rat.intCast_ofNat]; grind)))
      · exact .inr (.inr (by grind))
  generalize q.floor = f at *
  have near (z : Rat) (hz : Finite64 z) := hr.nearest z hz
  have hxy := abs_cases (x - y)
  by_cases hf3 : e = 0 ∨ 2^52 ≤ f ∨ f < -2^52
  · have hy := finite_le hr.finite
    have hy' := finite_le (finite_neg hr.finite)
    rcases grid_split f e y hr.finite hf3 with h | h
    · left
      by_cases hlt : y = f * binary64Step e
      · exact hlt
      · have h3 := near _ (grid_finite f e he (by omega) (by
          rintro rfl h0
          rw [show f = -9007199254740992 by omega, Rat.intCast_neg, Rat.intCast_ofNat] at h
          grind))
        have := abs_cases (x - f * binary64Step e)
        grind
    · right
      by_cases hlt : y = f * binary64Step e + binary64Step e
      · exact hlt
      · have h3 := near _ (grid_finite (f + 1) e he (by omega) (by
          rintro rfl h0
          rw [show f = 9007199254740991 by omega, Rat.intCast_ofNat] at h
          grind))
        rw [Rat.intCast_add, Rat.intCast_one, Rat.add_mul, Rat.one_mul] at h3
        have := abs_cases (x - (f * binary64Step e + binary64Step e))
        grind
  · -- Only the exact power of two at the lower end of a negative binade remains.
    left
    have hx : x ≤ -4503599627370496 * binary64Step e := by
      rcases hc with h | h | h
      · omega
      · omega
      · exact h
    have hf4 : f = -4503599627370496 := by
      have : -4503599627370496 ≤ f := by omega
      have h5 : f * binary64Step e ≤
          ((-4503599627370496 : Int) : Rat) * binary64Step e := by
        rw [Rat.intCast_neg, Rat.intCast_ofNat]
        exact Rat.le_trans hlo hx
      have := Rat.intCast_le_intCast.1 (Rat.le_of_mul_le_mul_right h5 hs)
      omega
    have h3 := near _ (grid_finite f e he (by omega) (by omega))
    have := abs_cases (x - f * binary64Step e)
    subst hf4
    rw [Rat.intCast_neg, Rat.intCast_ofNat] at *
    grind

theorem reportedMean_iff (mean : Rat) (n : Nat) (reported : Rat) :
    reportedMean mean n reported ↔
      0 < n ∧ ∃ subtotal, nearest64 (mean * n) subtotal ∧ nearest64 (subtotal / n) reported := by
  refine ⟨reportedMean_sound mean n reported, fun ⟨hn, s, h1, h2⟩ => ?_⟩
  simp only [reportedMean, Bool.and_eq_true, Bool.or_eq_true, decide_eq_true_eq]
  refine ⟨hn, (nearest64_candidates _ _ h1).imp (fun h => ?_) (fun h => ?_)⟩ <;>
    rw [← h] <;> exact ⟨h1, h2⟩

private theorem quotient_range {s : Rat} (hs : Finite64 s) {n : Nat} (hn : 0 < n) :
    (s / n).abs < overflow64 := by
  have h1 := finite_le hs
  have h2 := finite_le (finite_neg hs)
  have h3 := step_pos 2045
  have hn' : (1 : Rat) ≤ n := Rat.natCast_le_natCast.2 hn
  have h4 : s / n * n = s := Rat.div_mul_cancel (by grind)
  have h5 := abs_cases (s / n)
  rw [overflow64_eq]
  generalize s / n = q at *
  rcases h5 with ⟨h5, h6⟩ | ⟨h5, h6⟩
  · have := Rat.mul_le_mul_of_nonneg_left hn' h5
    grind
  · have := Rat.mul_le_mul_of_nonneg_left hn' (show 0 ≤ -q by grind)
    grind

theorem reportedMean_iff_rounds (mean : Rat) (n : Nat) (reported : Rat) :
    reportedMean mean n reported ↔ 0 < n ∧ (mean * n).abs < overflow64 ∧
      ∃ subtotal, RoundsTiesToEven (mean * n) subtotal ∧
        RoundsTiesToEven (subtotal / n) reported := by
  simp only [reportedMean_iff, nearest64_iff]
  constructor
  · rintro ⟨hn, s, ⟨h1, h2⟩, h3, -⟩
    exact ⟨hn, h2, s, h1, h3⟩
  · rintro ⟨hn, h2, s, h1, h3⟩
    exact ⟨hn, s, ⟨h1, h2⟩, h3, quotient_range h1.finite hn⟩

theorem reportedMean_exists (mean : Rat) (n : Nat) (hn : 0 < n)
    (hx : (mean * n).abs < overflow64) : ∃ reported, reportedMean mean n reported := by
  obtain ⟨s, h1⟩ := nearest64_exists _ hx
  obtain ⟨y, h2⟩ := nearest64_exists _ (quotient_range (nearest64_rounds _ _ h1).finite hn)
  exact ⟨y, (reportedMean_iff mean n y).2 ⟨hn, s, h1, h2⟩⟩

theorem reportedMean_rounds (mean : Rat) (n : Nat) (reported : Rat)
    (ok : reportedMean mean n reported) :
    0 < n ∧ ∃ subtotal, RoundsTiesToEven (mean * n) subtotal ∧
      RoundsTiesToEven (subtotal / n) reported :=
  let ⟨hn, _, h⟩ := (reportedMean_iff_rounds mean n reported).1 ok
  ⟨hn, h⟩

theorem reportedMean_unique {mean a b : Rat} {n : Nat} (ha : reportedMean mean n a)
    (hb : reportedMean mean n b) : a = b := by
  obtain ⟨-, s, h1, h2⟩ := reportedMean_sound mean n a ha
  obtain ⟨-, t, h3, h4⟩ := reportedMean_sound mean n b hb
  rw [nearest64_unique h1 h3] at h2
  exact nearest64_unique h2 h4

end Spike.Linear
