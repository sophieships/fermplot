import Bounds

open Std Lean.Grind
namespace Spike.Linear

variable {R : Type} [CommRing R]

def Quartic (f : R → R) : Prop :=
  ∃ a b c d k : R, ∀ x, f x = a + b*x + c*x*x + d*x*x*x + k*x*x*x*x

-- Scaling the Bernstein coefficients by 36 keeps interpolation over the target ring division-free.
def ctrl (i : Fin 5) (a b c d k : R) : R :=
  match i with
  | 0 => 36*a
  | 1 => 144*b - 39*a - 108*c + 48*d - 9*k
  | 2 => 26*a - 128*b + 240*c - 128*d + 26*k
  | 3 => 48*b - 9*a - 108*c + 144*d - 39*k
  | 4 => 36*k

def step (w : Interval) : Rat := (w.hi - w.lo)/4

private def blend (u v a b : R) : R := u*a + v*b

private def casteljau (u v : R) (c : Fin 5 → R) : R :=
  let m := blend u v
  let c₀ := m (c 0) (c 1)
  let c₁ := m (c 1) (c 2)
  let c₂ := m (c 2) (c 3)
  let c₃ := m (c 3) (c 4)
  m (m (m c₀ c₁) (m c₁ c₂)) (m (m c₁ c₂) (m c₂ c₃))

private theorem interpolation (l r x : R) (f : R → R) (hf : Quartic f) :
    casteljau (l+4*r-x) (x-l)
      (fun i => ctrl i (f l) (f (l+r)) (f (l+2*r)) (f (l+3*r)) (f (l+4*r))) =
    36 * (4*r)^4 * f x := by
  obtain ⟨a, b, c, d, k, h⟩ := hf
  simp only [casteljau, blend, ctrl, h]
  grind

variable [LE R] [LT R]

theorem cast_nat (e : Embedding R) (n : Nat) :
    e.cast (@OfNat.ofNat Rat n (Semiring.ofNat n)) = @OfNat.ofNat R n (Semiring.ofNat n) := by
  induction n with
  | zero => exact e.zero
  | succ n ih =>
    rw [Semiring.ofNat_succ (α := Rat) n, Semiring.ofNat_succ (α := R) n, e.add, e.one, ih]

def coeff (e : Embedding R) (w : Interval) (i : Fin 5) (f : R → R) : R :=
  ctrl i (f (e.cast w.lo)) (f (e.cast (w.lo + step w))) (f (e.cast (w.lo + 2*step w)))
    (f (e.cast (w.lo + 3*step w))) (f (e.cast (w.lo + 4*step w)))

def Sign (strict : Bool) (v : R) : Prop := if strict then 0 < v else 0 ≤ v

variable [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

private theorem blend_sign {u v : R} (hu : 0 ≤ u) (hv : 0 ≤ v) (hp : 0 < u + v)
    {s : Bool} {a b : R} (ha : Sign s a) (hb : Sign s b) : Sign s (blend u v a b) := by
  cases s <;> simp [Sign, blend] at ha hb ⊢
  · have := OrderedRing.mul_nonneg hu ha
    have := OrderedRing.mul_nonneg hv hb
    grind
  · rcases show 0 < u ∨ 0 < v by grind with h | h
    · have := OrderedRing.mul_pos h ha
      have := OrderedRing.mul_nonneg hv (le_of_lt hb)
      grind
    · have := OrderedRing.mul_nonneg hu (le_of_lt ha)
      have := OrderedRing.mul_pos h hb
      grind

private theorem casteljau_sign {u v : R} (hu : 0 ≤ u) (hv : 0 ≤ v) (hp : 0 < u + v)
    {s : Bool} {c : Fin 5 → R} (ok : ∀ i, Sign s (c i)) :
    Sign s (casteljau u v c) := by
  dsimp only [casteljau]
  repeat' first | apply blend_sign hu hv hp | exact ok _

private theorem unscale {a v : R} {s : Bool} (ha : 0 < a) (h : Sign s (a*v)) : Sign s v := by
  cases s <;> simp [Sign] at h ⊢
  · exact not_lt.mp fun hv => not_lt.mpr h (OrderedRing.mul_neg_of_pos_of_neg ha hv)
  · exact not_le.mp fun hv => not_le.mpr h
      (OrderedRing.mul_nonpos_of_nonneg_of_nonpos (le_of_lt ha) hv)

theorem coeff_sound (e : Embedding R) (w : Interval) (iStrict : Bool) (f : R → R)
    (hf : Quartic f) (hw : w.lo ≤ w.hi) (ok : ∀ i, Sign iStrict (coeff e w i f))
    (x : R) (hx : e.cast w.lo ≤ x ∧ x ≤ e.cast w.hi) : Sign iStrict (f x) := by
  rcases (show w.lo < w.hi ∨ w.lo = w.hi by grind) with hw | hw
  case inr =>
    have eq : x = e.cast w.lo := by rw [← hw] at hx; exact le_antisymm hx.2 hx.1
    rw [eq]
    exact unscale (show (0 : R) < 36 by grind) (ok 0)
  have he : 4 * step w = w.hi - w.lo := by
    rw [Rat.mul_comm, step, Rat.div_mul_cancel (by decide)]
  have width := congrArg e.cast he
  simp only [e.mul, cast_nat e, e.sub] at width
  have := e.lt hw
  have pos : 0 < 4 * e.cast (step w) := by grind
  have sq := OrderedRing.mul_pos pos pos
  have fourth : 0 < (4 * e.cast (step w))^4 := by
    have := OrderedRing.mul_pos sq sq
    grind
  apply unscale (OrderedRing.mul_pos (show (0 : R) < 36 by grind) fourth)
  rw [← interpolation (e.cast w.lo) _ x f hf]
  apply casteljau_sign (by grind) (by grind) (by grind)
  simpa only [coeff, e.add, e.mul, cast_nat e] using ok

end Spike.Linear
