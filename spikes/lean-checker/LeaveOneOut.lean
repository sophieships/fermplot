import Interpolation

open Std Lean.Grind
namespace Spike.Linear

variable {n p : Nat} {R : Type} [CommRing R]

/-- The measurements with row `i` deleted. -/
def others (y : Vec n R) (i : Fin n) : Vec (n-1) R := fun k => y (skip i k)

theorem total_skip (x : Vec n R) (i : Fin n) : total x = x i + total (others x i) := by
  induction n with
  | zero => exact i.elim0
  | succ n ih =>
    cases i using Fin.cases with
    | zero => rfl
    | succ j =>
      cases n with
      | zero => exact j.elim0
      | succ m =>
        have tail : total (fun k : Fin m => others x j.succ k.succ) =
            total (others (fun k => x k.succ) j) := by
          refine congrArg (total (k := m)) (funext fun k => ?_)
          simp only [others, skip, Fin.val_succ, Nat.add_lt_add_iff_right]
          split <;> rfl
        have h : total (fun k => x k.succ) = x j.succ + total (others (fun k => x k.succ) j) :=
          ih _ j
        change x 0 + total (fun k => x k.succ) =
          x j.succ + (x 0 + total fun k : Fin m => others x j.succ k.succ)
        rw [tail, h]
        grind

theorem tr_without (X : Mat n p R) (y : Vec n R) (i : Fin n) (a : Fin p) :
    mv (tr X) y a = X i a * y i + mv (tr (without X i)) (others y i) a :=
  total_skip _ i

theorem gram_without (X : Mat n p R) (i : Fin n) (c : Vec p R) (a : Fin p) :
    mv (gram X) c a = X i a * dot (X i) c + mv (gram (without X i)) c a := by
  rw [gram_action, gram_action, tr_without]
  rfl

theorem rss_without (X : Mat n p R) (y : Vec n R) (i : Fin n) (c : Vec p R) :
    rss X y c = (y i - dot (X i) c) * (y i - dot (X i) c) +
      rss (without X i) (others y i) c :=
  total_skip _ i

/-- Solving with row `i` deleted is solving the full system with that row's own term moved to the
right-hand side. -/
theorem without_solution {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) (i : Fin n)
    {c w : Vec p R} (h : mv (gram (without X i)) c = w) :
    c = mv B (diff w fun a => X i a * -dot (X i) c) := by
  apply unique_solution inv
  rw [inv]
  funext a
  rw [gram_without, h]
  simp only [diff]
  grind

private theorem mv_shift (B : Mat n p R) (w x : Vec p R) (s : R) :
    mv B (diff w fun a => x a * s) = diff (mv B w) fun a => mv B x a * s := by
  rw [mv_diff]
  congr 1
  exact funext fun a => dot_scale (B a) x s

private theorem dot_shift (q w x : Vec p R) (s : R) :
    dot q (diff w fun a => x a * s) = dot q w - dot q x * s := by
  rw [dot_comm, dot_diff, dot_comm w, dot_comm _ q, dot_scale]

/-- Deleting row `i` raises the leverage of any `q` by its squared covariance with that row over
`1 - leverage`. -/
theorem without_leverage {X : Mat n p R} {B D : Mat p p R} (inv : RightInverse X B) {i : Fin n}
    (del : RightInverse (without X i) D) (q : Vec p R) :
    (1 - leverage B (X i)) * (leverage D q - leverage B q) =
      dot q (mv B (X i)) * dot q (mv B (X i)) := by
  have h := without_solution inv i (del q)
  rw [mv_shift] at h
  have own := congrArg (dot (X i)) h
  have at_q := congrArg (dot q) h
  rw [dot_shift] at own at_q
  have swap : dot (X i) (mv B q) = dot q (mv B (X i)) := by rw [inverse_swap inv, dot_comm]
  rw [swap] at own
  simp only [leverage] at *
  grind

theorem without_reciprocal {X : Mat n p R} {B D : Mat p p R} (inv : RightInverse X B) {i : Fin n}
    (del : RightInverse (without X i) D) :
    (1 - leverage B (X i)) * (1 + leverage D (X i)) = 1 := by
  have h := without_leverage inv del (X i)
  change _ = leverage B (X i) * leverage B (X i) at h
  grind

/-- The Sherman–Morrison inverse without a row `x`, for `s` the reciprocal of `1 - leverage`. -/
def downdate (B : Mat p p R) (x : Vec p R) (s : R) : Mat p p R :=
  fun a b => B a b + mv B x a * mv B x b * s

theorem downdate_action (B : Mat p p R) (x z : Vec p R) (s : R) :
    mv (downdate B x s) z = mv B (diff z fun a => x a * -(dot (mv B x) z * s)) := by
  rw [mv_shift]
  funext a
  have row : downdate B x s a = diff (B a) fun b => mv B x b * -(mv B x a * s) := by
    funext b
    simp only [downdate, diff]
    grind
  change dot (downdate B x s a) z = dot (B a) z - _
  rw [row, dot_comm, dot_shift, dot_comm z, dot_comm z]
  grind

theorem downdate_inverse {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) {i : Fin n}
    {s : R} (hs : (1 - leverage B (X i)) * s = 1) :
    RightInverse (without X i) (downdate B (X i) s) := by
  intro z
  funext a
  have full := gram_without X i (mv (downdate B (X i) s) z) a
  have own : dot (X i) (mv (downdate B (X i) s) z) = dot (mv B (X i)) z * s := by
    rw [downdate_action, mv_shift, dot_shift, inverse_swap inv]
    simp only [leverage] at hs
    grind
  rw [own, downdate_action, inv, ← downdate_action] at full
  simp only [diff] at full
  grind

/-- Over any commutative ring, the design without row `i` is invertible exactly when
`1 - leverage` is. -/
theorem without_inverse_iff {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) (i : Fin n) :
    (∃ D, RightInverse (without X i) D) ↔ ∃ s, (1 - leverage B (X i)) * s = 1 :=
  ⟨fun ⟨_, del⟩ => ⟨_, without_reciprocal inv del⟩, fun ⟨_, hs⟩ => ⟨_, downdate_inverse inv hs⟩⟩

/-- `c` solves the normal equations of the design and measurements without row `i`. -/
def FitWithout (X : Mat n p R) (y : Vec n R) (i : Fin n) (c : Vec p R) : Prop :=
  mv (gram (without X i)) c = mv (tr (without X i)) (others y i)

theorem beta_without {X : Mat n p R} {D : Mat p p R} {i : Fin n}
    (del : RightInverse (without X i) D) (y : Vec n R) :
    FitWithout X y i (beta (without X i) D (others y i)) := del _

section Press
variable {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) {y : Vec n R} {i : Fin n}
  {c : Vec p R} (fit : FitWithout X y i c)
include inv fit

/-- Row `i` moves the coefficients along `B xᵢ` by its error under the fit that never saw it. -/
theorem coefficients_without :
    c = diff (beta X B y) fun a => mv B (X i) a * (y i - dot (X i) c) := by
  rw [beta, ← mv_shift]
  refine (without_solution inv i fit).trans (congrArg (mv B) (funext fun a => ?_))
  have := tr_without X y i a
  simp only [diff]
  grind

/-- Row `i` moves the prediction at `q` by its deleted error times its hat weight there. -/
theorem influence (q : Vec p R) :
    dot q (beta X B y) - dot q c = dot q (mv B (X i)) * (y i - dot (X i) c) := by
  have h := congrArg (dot q) (coefficients_without inv fit)
  rw [dot_shift] at h
  grind

/-- The PRESS identity. It also holds at leverage one, where it says the full fit passes through
`y i` and nothing about `c`. -/
theorem press : (1 - leverage B (X i)) * (y i - dot (X i) c) = y i - mv X (beta X B y) i := by
  have h := influence inv fit (X i)
  change dot (X i) _ - _ = leverage B (X i) * _ at h
  change _ = y i - dot (X i) _
  grind

theorem rss_update :
    rss X y (beta X B y) = rss (without X i) (others y i) c +
      (y i - mv X (beta X B y) i) * (y i - dot (X i) c) := by
  let d := y i - dot (X i) c
  let r := diff y (mv X (beta X B y))
  have normal : mv (tr X) r = fun _ => 0 := by
    funext a
    change mv (tr X) (diff y (mv X (beta X B y))) a = 0
    rw [mv_diff, ← gram_action, beta, inv]
    simp only [diff]
    grind
  have rv : dot r (hat X B i) = 0 := by rw [hat, adjoint, normal, dot_zero]
  have hh : dot (hat X B i) (hat X B i) = leverage B (X i) := (leverage_identity inv _).symm
  have residual : diff y (mv X c) = diff r fun j => hat X B i j * -d := by
    have h := congrArg (mv X) (coefficients_without inv fit)
    rw [mv_shift] at h
    funext j
    have := congrFun h j
    simp only [r, d, diff, hat] at *
    grind
  have split := rss_without X y i c
  have own := press inv fit
  rw [rss, residual, dot_shift, dot_comm _ r, dot_comm _ (hat X B i), dot_shift, dot_shift,
    dot_comm (hat X B i) r, rv, hh] at split
  change dot r r = _
  simp only [d] at split
  grind

end Press

variable [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

theorem lt_one_of_without {X : Mat n p R} {B D : Mat p p R} (inv : RightInverse X B) {i : Fin n}
    (del : RightInverse (without X i) D) : leverage B (X i) < 1 := by
  refine lt_of_le_of_ne (leverage_le_one inv i) fun h => ?_
  exact leverage_one_no_inverse inv h D del

theorem without_inverse_iff_lt {X : Mat n p Rat} {B : Mat p p Rat} (inv : RightInverse X B)
    (i : Fin n) : (∃ D, RightInverse (without X i) D) ↔ leverage B (X i) < 1 :=
  ⟨fun ⟨_, del⟩ => lt_one_of_without inv del,
    fun h => ⟨_, downdate_inverse inv (Rat.mul_inv_cancel _ (by grind))⟩⟩

/-- The error of run `i` under the fit to the other runs, computed without refitting. -/
def deletedError (s : Study n) (m : Model) (i : Fin n) : Rat :=
  (s.y i - dot (features (s.points i)) m.b) *
    (1 - leverage m.inv.matrix (features (s.points i)))⁻¹

variable {e : Embedding R}

omit [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R] in
private theorem reciprocal {h : Rat} (lt : h < 1) : (1 - e.cast h) * e.cast (1 - h)⁻¹ = 1 := by
  rw [← e.one, ← e.sub, ← e.mul, Rat.mul_inv_cancel _ (by grind)]

theorem FitBox.without_inverse_iff {s : Study n} {m : Model} (fit : FitBox e s m) (i : Fin n) :
    (∃ D, RightInverse (without (liftM e.cast (design s.points)) i) D) ↔
      leverage m.inv.matrix (features (s.points i)) < 1 := by
  obtain ⟨_, inv, _⟩ := fit
  have cast := cast_leverage e m.inv.matrix (features (s.points i))
  constructor
  · rintro ⟨D, del⟩
    have lt := lt_one_of_without inv del
    refine Rat.not_le.mp fun le => (not_le.mpr lt) ?_
    have := e.le le
    rwa [cast, e.one] at this
  · intro lt
    have hs := reciprocal (e := e) lt
    rw [cast] at hs
    exact ⟨_, downdate_inverse inv hs⟩

/-- The largest training leverage is below one exactly when every run can be left out. -/
theorem FitBox.leverage_lt_one_iff {s : Study n} {m : Model} (fit : FitBox e s m) :
    m.H < 1 ↔ ∀ i, ∃ D, RightInverse (without (liftM e.cast (design s.points)) i) D := by
  have each := fit.without_inverse_iff
  obtain ⟨_, _, _, _, _, _, ⟨i, hi⟩, all⟩ := fit
  have cast (j) := cast_leverage e m.inv.matrix (features (s.points j))
  constructor
  · intro lt j
    refine (each j).mpr (lt_of_le_of_lt ((reflect_le e _ _).mp ?_) lt)
    rw [cast]
    exact all j
  · intro h
    refine lt_of_le_of_lt ((reflect_le e _ _).mp ?_) ((each i).mp (h i))
    rw [cast]
    exact le_of_eq hi

/-- For a checked fit, `deletedError` and the drop in RSS are those of the unique least-squares fit
to the other runs. -/
theorem FitBox.leave_one_out {s : Study n} {m : Model} (fit : FitBox e s m) (i : Fin n)
    (lt : leverage m.inv.matrix (features (s.points i)) < 1) :
    let X := liftM e.cast (design s.points)
    let W := without X i
    let Y := others (liftV e.cast s.y) i
    ∃ c, (∀ z, rss W Y c ≤ rss W Y z ∧ (rss W Y z = rss W Y c → z = c)) ∧
      e.cast (deletedError s m i) = e.cast (s.y i) - dot (X i) c ∧
      e.cast (m.variance * ((n-10 : Nat) : Rat) -
        (s.y i - dot (features (s.points i)) m.b) * deletedError s m i) = rss W Y c := by
  obtain ⟨D, del⟩ := (fit.without_inverse_iff i).mpr lt
  obtain ⟨_, inv, hb, _, _, hr, _⟩ := fit
  have error := press inv (beta_without del (liftV e.cast s.y))
  have drop := rss_update inv (beta_without del (liftV e.cast s.y))
  have hs := reciprocal (e := e) lt
  have lev : leverage (liftM e.cast m.inv.matrix) (liftM e.cast (design s.points) i) =
      e.cast (leverage m.inv.matrix (features (s.points i))) := (cast_leverage e _ _).symm
  have own : mv (liftM e.cast (design s.points)) (liftV e.cast m.b) i =
      e.cast (dot (features (s.points i)) m.b) := (cast_dot e _ _).symm
  have yi : liftV e.cast s.y i = e.cast (s.y i) := rfl
  rw [← hb, own, yi] at error drop
  rw [lev] at error
  rw [← hr] at drop
  let W := without (liftM e.cast (design s.points)) i
  have value : e.cast (deletedError s m i) = e.cast (s.y i) -
      dot (liftM e.cast (design s.points) i) (beta W D (others (liftV e.cast s.y) i)) := by
    rw [deletedError, e.mul, e.sub, ← error]
    grind
  refine ⟨beta W D (others (liftV e.cast s.y) i), least_squares del _, value, ?_⟩
  rw [e.sub, e.mul, e.mul, value, e.sub]
  grind

end Spike.Linear
