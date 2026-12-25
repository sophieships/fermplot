import BoxModel

open Std Lean.Grind
namespace Spike.Linear

variable {n p : Nat} {R : Type} [CommRing R]

/-- Column `i` of `X B Xᵀ`: how every fitted value responds to the measurement in row `i`. -/
def hat (X : Mat n p R) (B : Mat p p R) (i : Fin n) : Vec n R := mv X (mv B (X i))

theorem hat_self (X : Mat n p R) (B : Mat p p R) (i : Fin n) :
    hat X B i i = leverage B (X i) := rfl

theorem unit_self (i : Fin n) : unit (R := R) i i = 1 := by simp [unit]

def skip (i : Fin n) (j : Fin (n-1)) : Fin n :=
  if j.val < i.val then ⟨j, by omega⟩ else ⟨j+1, by omega⟩

/-- The design with row `i` deleted. -/
def without (X : Mat n p R) (i : Fin n) : Mat (n-1) p R := fun j => X (skip i j)

theorem skip_range (i j : Fin n) : (∃ k, skip i k = j) ↔ j ≠ i := by
  constructor
  · rintro ⟨k, rfl⟩ h
    have := congrArg Fin.val h
    simp only [skip] at this
    split at this <;> simp only at this <;> omega
  · intro h
    have hv : j.val ≠ i.val := fun h' => h (Fin.ext h')
    by_cases hj : j.val < i.val
    · exact ⟨⟨j, by omega⟩, by simp [skip, hj]⟩
    · refine ⟨⟨j-1, by omega⟩, Fin.ext ?_⟩
      simp only [skip]
      split <;> simp only <;> omega

theorem without_agree (X : Mat n p R) (i : Fin n) (u v : Vec p R) :
    mv (without X i) u = mv (without X i) v ↔ ∀ j, j ≠ i → mv X u j = mv X v j := by
  constructor
  · intro h j hj
    obtain ⟨k, rfl⟩ := (skip_range i j).mpr hj
    exact congrFun h k
  · intro h
    funext k
    exact h _ ((skip_range i _).mp ⟨k, rfl⟩)

theorem inverse_swap {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B)
    (a b : Vec p R) : dot a (mv B b) = dot (mv B a) b := by
  have h := gram_swap X (mv B a) (mv B b)
  rwa [inv, inv] at h

theorem fitted_eq_hat {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B)
    (y : Vec n R) (i : Fin n) : mv X (beta X B y) i = dot (hat X B i) y := by
  change dot (X i) (mv B (mv (tr X) y)) = _
  rw [inverse_swap inv, dot_comm, ← adjoint, dot_comm]
  rfl

theorem hat_reproduces {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B)
    (i : Fin n) (c : Vec p R) : dot (hat X B i) (mv X c) = mv X c i := by
  rw [adjoint, hat, ← gram_action, inv]
  rfl

theorem leverage_gap {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) (i : Fin n) :
    dot (diff (unit i) (hat X B i)) (diff (unit i) (hat X B i)) = 1 - leverage B (X i) := by
  have self : dot (hat X B i) (hat X B i) = leverage B (X i) := (leverage_identity inv _).symm
  rw [dot_diff, dot_unit, dot_comm (hat X B i), dot_diff, dot_unit, self]
  simp only [diff, unit_self, hat_self]
  grind

theorem exact_blind {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) {i : Fin n}
    (h : hat X B i = unit i) {y z : Vec n R} (same : ∀ j, j ≠ i → y j = z j) :
    rss X y (beta X B y) = rss X z (beta X B z) := by
  let u : Vec p R := fun k => mv B (X i) k * (y i - z i)
  have shift : diff y (mv X u) = z := by
    funext j
    have hu : mv X u j = unit i j * (y i - z i) := by
      rw [← h]
      exact dot_scale (X j) (mv B (X i)) (y i - z i)
    simp only [diff, hu, unit]
    split
    · subst j
      grind
    · have := same j (Ne.symm (by assumption))
      grind
  rw [← (translated inv y u).2, shift]

variable [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

theorem leverage_le_one {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) (i : Fin n) :
    leverage B (X i) ≤ 1 := by
  have h := (squares (diff (unit i) (hat X B i))).1
  rw [leverage_gap inv] at h
  grind

theorem leverage_one_iff_hat {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B)
    (i : Fin n) : leverage B (X i) = 1 ↔ hat X B i = unit i := by
  constructor
  · intro h
    have hz := (squares (diff (unit i) (hat X B i))).2 (by rw [leverage_gap inv]; grind)
    funext j
    have := congrFun hz j
    simp only [diff] at this
    grind
  · intro h
    rw [← hat_self, h, unit_self]

theorem leverage_one_iff_exact {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B)
    (i : Fin n) : leverage B (X i) = 1 ↔ ∀ y, mv X (beta X B y) i = y i := by
  constructor
  · intro h y
    rw [fitted_eq_hat inv, (leverage_one_iff_hat inv i).mp h, dot_unit]
  · intro h
    have := h (unit i)
    rwa [fitted_eq_hat inv, dot_comm, dot_unit, hat_self, unit_self] at this

theorem leverage_one_iff_direction {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B)
    (i : Fin n) : leverage B (X i) = 1 ↔ ∃ c, mv X c = unit i := by
  refine ⟨fun h => ⟨_, (leverage_one_iff_hat inv i).mp h⟩, fun ⟨c, hc⟩ => ?_⟩
  have h := hat_reproduces inv i c
  rwa [hc, dot_comm, dot_unit, hat_self, unit_self] at h

/-- Full leverage means the remaining rows no longer determine the coefficients. -/
theorem leverage_one_iff_without {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B)
    (i : Fin n) : leverage B (X i) = 1 ↔
      ∃ u v, u ≠ v ∧ mv (without X i) u = mv (without X i) v := by
  simp only [without_agree]
  constructor
  · intro h
    obtain ⟨c, hc⟩ := (leverage_one_iff_direction inv i).mp h
    have zero : mv X (diff c c) = fun _ => 0 := by
      rw [mv_diff]
      funext j
      simp only [diff]
      grind
    refine ⟨c, diff c c, fun eq => ?_, fun j hj => ?_⟩
    · have := congrFun (hc.symm.trans ((congrArg (mv X) eq).trans zero)) i
      have := OrderedRing.zero_lt_one (R := R)
      simp only [unit] at *
      grind
    · rw [hc, zero]
      simp [unit, Ne.symm hj]
  · rintro ⟨u, v, ne, same⟩
    let s := mv X u i - mv X v i
    have gap : mv X (diff u v) = fun j => unit i j * s := by
      rw [mv_diff]
      funext j
      simp only [diff, unit]
      split
      · subst j
        grind
      · have := same j (Ne.symm (by assumption))
        grind
    have hs : s ≠ 0 := fun hs => ne (injective inv (by
      funext j
      have := congrFun gap j
      rw [mv_diff, hs] at this
      simp only [diff] at this
      grind))
    have h := hat_reproduces inv i (diff u v)
    rw [gap, dot_scale, dot_comm, dot_unit, hat_self] at h
    simp only [unit_self] at h
    have le := leverage_le_one inv i
    rcases lt_trichotomy (leverage B (X i)) 1 with lt | eq | gt
    · have pos : 0 < 1 - leverage B (X i) := by grind
      rcases lt_trichotomy 0 s with hp | hp | hp
      · have := OrderedRing.mul_pos pos hp
        grind
      · exact absurd hp.symm hs
      · have := OrderedRing.mul_pos pos (show 0 < -s by grind)
        grind
    · exact eq
    · grind

theorem leverage_one_no_inverse {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B)
    {i : Fin n} (h : leverage B (X i) = 1) (D : Mat p p R) : ¬RightInverse (without X i) D := by
  obtain ⟨u, v, ne, same⟩ := (leverage_one_iff_without inv i).mp h
  exact fun other => ne (injective other same)

variable {e : Embedding R}

theorem FitBox.leverage_le_one {s : Study n} {m : Model} (fit : FitBox e s m) : m.H ≤ 1 := by
  obtain ⟨_, inv, _, _, _, _, ⟨i, hi⟩, _⟩ := fit
  rw [← reflect_le e, hi, e.one]
  exact Linear.leverage_le_one inv i

/-- The largest training leverage is one exactly when some run is fitted without error whatever it
measured. -/
theorem FitBox.leverage_one_iff {s : Study n} {m : Model} (fit : FitBox e s m) :
    m.H = 1 ↔ ∃ i, ∀ y, mv (liftM e.cast (design s.points))
      (beta (liftM e.cast (design s.points)) (liftM e.cast m.inv.matrix) y) i = y i := by
  have top := fit.leverage_le_one
  obtain ⟨_, inv, _, _, _, _, ⟨i, hi⟩, all⟩ := fit
  constructor
  · intro h
    rw [h, e.one] at hi
    exact ⟨i, (leverage_one_iff_exact inv i).mp hi.symm⟩
  · rintro ⟨j, hj⟩
    have le := all j
    rw [(leverage_one_iff_exact inv j).mpr hj, ← e.one, reflect_le] at le
    exact Rat.le_antisymm top le

theorem FitBox.leverage_one {s : Study n} {m : Model} (fit : FitBox e s m) (h : m.H = 1) :
    let X := liftM e.cast (design s.points)
    let B := liftM e.cast m.inv.matrix
    ∃ i, dot (features (s.points i)) m.b = s.y i ∧
      (∀ y, mv X (beta X B y) i = y i) ∧
      (∀ y z, (∀ j, j ≠ i → y j = z j) → rss X y (beta X B y) = rss X z (beta X B z)) ∧
      ∀ D, ¬RightInverse (without X i) D := by
  obtain ⟨i, hi⟩ := fit.leverage_one_iff.mp h
  obtain ⟨_, inv, hb, _⟩ := fit
  have full := (leverage_one_iff_exact inv i).mpr hi
  refine ⟨i, ?_, hi, fun _ _ => exact_blind inv ((leverage_one_iff_hat inv i).mp full),
    leverage_one_no_inverse inv full⟩
  have here := hi (liftV e.cast s.y)
  rw [← hb, ← cast_mv] at here
  exact Rat.le_antisymm ((reflect_le e _ _).mp (le_of_eq here))
    ((reflect_le e _ _).mp (le_of_eq here.symm))

end Spike.Linear
