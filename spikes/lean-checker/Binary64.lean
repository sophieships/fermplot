import Bounds

namespace Spike.Linear

-- Index zero covers both subnormals and the lowest normal binade.
def binary64Step (e : Nat) : Rat := 2^e / 2^1074

-- The predecessor of a positive power of two can be in a finer binade.
-- Reflection gives the successor spacing for a negative significand.
def binary64GapBelow (e : Nat) (m : Int) : Rat :=
  if 0 < e ∧ m = 2^52 then binary64Step e / 2 else binary64Step e

def binade (q : Rat) : Nat :=
  if q = 0 then 0 else q.num.natAbs.log2 + 1022 - q.den.log2

private def withinHalf (m : Int) (err gap : Rat) : Bool :=
  decide (err < gap/2 ∨ err = gap/2 ∧ m % 2 = 0)

def nearest64 (exact observed : Rat) : Bool :=
  let e := binade observed
  decide (e ≤ 2045) &&
    (let m := (observed / binary64Step e).num
     decide (m.natAbs < 2^53 ∧ (e = 0 ∨ 2^52 ≤ m.natAbs) ∧ observed = m * binary64Step e) &&
     withinHalf m (observed - exact) (binary64GapBelow e m) &&
     withinHalf m (exact - observed) (binary64GapBelow e (-m)))

theorem nearest64_sound (exact observed : Rat) (ok : nearest64 exact observed) :
    ∃ (e : Nat) (m : Int), e ≤ 2045 ∧ m.natAbs < 2^53 ∧ (e = 0 ∨ 2^52 ≤ m.natAbs) ∧
      observed = m * binary64Step e ∧
      observed - exact ≤ binary64GapBelow e m / 2 ∧
      exact - observed ≤ binary64GapBelow e (-m) / 2 ∧
      (observed - exact = binary64GapBelow e m / 2 ∨
       exact - observed = binary64GapBelow e (-m) / 2 → m % 2 = 0) := by
  refine ⟨binade observed, (observed / binary64Step (binade observed)).num, ?_⟩
  simp only [nearest64, withinHalf, Bool.and_eq_true, decide_eq_true_eq] at ok
  grind

-- For a quotient that is not dyadic, binade can be one too large.
def exactBinade (q : Rat) : Nat :=
  let e := min 2045 (binade q)
  if q.abs < 2^52 * binary64Step e then e - 1 else e

-- Public raw means use fsum followed by division. The fit still uses the exact mean.
def reportedMean (mean : Rat) (n : Nat) (reported : Rat) : Bool :=
  let total := mean * n
  let step := binary64Step (exactBinade total)
  let lower : Rat := (total / step).floor * step
  let valid := fun v => nearest64 total v && nearest64 (v / n) reported
  decide (0 < n) && (valid lower || valid (lower + step))

theorem reportedMean_sound (mean : Rat) (n : Nat) (reported : Rat)
    (ok : reportedMean mean n reported) :
    0 < n ∧ ∃ subtotal, nearest64 (mean * n) subtotal ∧ nearest64 (subtotal / n) reported := by
  simp only [reportedMean, Bool.and_eq_true, Bool.or_eq_true, decide_eq_true_eq] at ok
  refine ⟨ok.1, ?_⟩
  rcases ok.2 with h | h <;> exact ⟨_, h⟩

end Spike.Linear
