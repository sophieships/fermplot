import LeaveOneOut

open Std Lean.Grind
namespace Spike.Linear

variable {n p : Nat}

/-- A design with the checked inverse of its normal matrix, which exists only at full column
rank. -/
structure CertifiedDesign (X : Mat n p Rat) where
  inv : Inverse p
  ok : gramCheck X inv

def CertifiedDesign.coefficients {X : Mat n p Rat} (D : CertifiedDesign X) (y : Vec n Rat) :
    Vector Rat p :=
  Vector.ofFn (beta X D.inv.matrix y)

/-- The error of run `i` under the fit to the other runs, from the full fit alone. It means nothing
at leverage one, where `Rat` inversion returns zero. -/
def looError {X : Mat n p Rat} (D : CertifiedDesign X) (y : Vec n Rat)
    (b : Vector Rat p) (i : Fin n) : Rat :=
  (y i - dot (X i) b.get) * (1 - leverage D.inv.matrix (X i))⁻¹

/-- The sum of squared leave-one-out errors, or `none` if some run cannot be left out. -/
def pressSum {X : Mat n p Rat} (D : CertifiedDesign X) (y : Vec n Rat) : Option Rat :=
  if ∀ i, leverage D.inv.matrix (X i) < 1 then
    let b := D.coefficients y
    some (total fun i => looError D y b i * looError D y b i)
  else none

section Rank
variable {R : Type} [CommRing R]

/-- The columns of `X` are linearly independent. -/
def FullRank (X : Mat n p R) : Prop := ∀ u, mv X u = (fun _ => 0) → u = fun _ => 0

private theorem mv_zero (X : Mat n p R) : mv X (fun _ => 0) = fun _ => 0 := by
  funext i
  exact (dot_comm _ _).trans (dot_zero _)

theorem fullRank_iff (X : Mat n p R) : FullRank X ↔ ∀ u v, mv X u = mv X v → u = v := by
  constructor
  · intro h u v same
    have := h (diff u v) (by
      rw [mv_diff, same]
      funext i
      simp only [diff]
      grind)
    funext i
    have := congrFun this i
    simp only [diff] at this
    grind
  · intro h u hu
    exact h _ _ (hu.trans (mv_zero X).symm)

private theorem shift (X : Mat n p R) (b v : Vec p R) (t : R) :
    mv X (diff b fun a => v a * t) = diff (mv X b) fun j => mv X v j * t := by
  rw [mv_diff]
  congr 1
  exact funext fun j => dot_scale (X j) v t

variable [LE R]

/-- `c` is the only least-squares fit. -/
def Refit (X : Mat n p R) (y : Vec n R) (c : Vec p R) : Prop :=
  ∀ z, rss X y c ≤ rss X y z ∧ (rss X y z = rss X y c → z = c)

/-- A least-squares fit is unique only at full column rank. -/
theorem Refit.fullRank {X : Mat n p R} {y : Vec n R} {c : Vec p R} (h : Refit X y c) :
    FullRank X := by
  intro u hu
  have same : mv X (diff c u) = mv X c := by
    rw [mv_diff, hu]
    funext i
    simp only [diff]
    grind
  have eq := (h (diff c u)).2 (by simp only [rss, same])
  funext a
  have := congrFun eq a
  simp only [diff] at this
  grind

variable [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]
  {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B)
include inv

/-- Deleting run `i` keeps full column rank exactly when its leverage is below one. -/
theorem retains_iff (i : Fin n) : FullRank (without X i) ↔ leverage B (X i) < 1 := by
  rw [fullRank_iff]
  constructor
  · intro h
    refine lt_of_le_of_ne (leverage_le_one inv i) fun one => ?_
    obtain ⟨u, v, ne, same⟩ := (leverage_one_iff_without inv i).mp one
    exact ne (h u v same)
  · intro lt u v same
    refine Classical.byContradiction fun ne => ?_
    have := (leverage_one_iff_without inv i).mpr ⟨u, v, ne, same⟩
    grind

omit inv in
/-- `B xᵢ` is a rank failure of the other runs when it predicts one at run `i` and zero
elsewhere. -/
theorem rank_witness {i : Fin n} (h : mv X (mv B (X i)) = unit i) :
    mv B (X i) ≠ (fun _ => 0) ∧ mv (without X i) (mv B (X i)) = fun _ => 0 := by
  constructor
  · intro zero
    have := congrFun h i
    rw [zero, mv_zero, unit_self] at this
    have := OrderedRing.zero_lt_one (R := R)
    grind
  · rw [← mv_zero (without X i), without_agree, mv_zero, h]
    intro j hj
    simp [unit, Ne.symm hj]

/-- At leverage one the left-out error can be any number at all, each reached by a least-squares fit
to the other runs. -/
theorem left_out_arbitrary (y : Vec n R) {i : Fin n} (dir : mv X (mv B (X i)) = unit i) (t : R) :
    ∃ c, (∀ z, rss (without X i) (others y i) c ≤ rss (without X i) (others y i) z) ∧
      y i - dot (X i) c = t := by
  let v := mv B (X i)
  let b := beta X B y
  have one : dot (X i) v = 1 := (congrFun dir i).trans (unit_self i)
  have move (c : Vec p R) (t : R) :
      dot (X i) (diff c fun a => v a * t) = dot (X i) c - t := by
    have := congrFun (shift X c v t) i
    change dot (X i) _ = dot (X i) c - dot (X i) v * t at this
    rw [this, one]
    grind
  have still (c : Vec p R) (t : R) :
      rss (without X i) (others y i) (diff c fun a => v a * t) =
        rss (without X i) (others y i) c := by
    have : mv (without X i) (diff c fun a => v a * t) = mv (without X i) c := by
      rw [shift, (rank_witness dir).2]
      funext j
      simp only [diff]
      grind
    simp only [rss, this]
  have through : dot (X i) b = y i := (leverage_one_iff_exact inv i).mp one y
  refine ⟨diff b fun a => v a * t, fun z => ?_, by rw [move, through]; grind⟩
  rw [still]
  let z' := diff z fun a => v a * (dot (X i) z - y i)
  have own : dot (X i) z' = y i := by rw [move]; grind
  have le := (least_squares inv y z').1
  rw [rss_without X y i, rss_without X y i z', own, still] at le
  change (y i - dot (X i) b) * (y i - dot (X i) b) + _ ≤ _ at le
  rw [through] at le
  grind

end Rank

section
variable {X : Mat n p Rat} (D : CertifiedDesign X)
  {R : Type} [CommRing R] [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]
  (e : Embedding R)

theorem CertifiedDesign.inverse : RightInverse X D.inv.matrix := gram_sound rationals X D.inv D.ok

theorem CertifiedDesign.get_coefficients (y : Vec n Rat) :
    (D.coefficients y).get = beta X D.inv.matrix y := by
  funext i
  simp [coefficients, Vector.get]
  rfl

theorem CertifiedDesign.retains_iff (i : Fin n) :
    FullRank (without (liftM e.cast X) i) ↔ leverage D.inv.matrix (X i) < 1 := by
  rw [Linear.retains_iff (gram_sound e X D.inv D.ok)]
  change leverage _ (liftV e.cast (X i)) < 1 ↔ _
  rw [← cast_leverage, ← e.one, ← not_le, reflect_le, Rat.not_le]

/-- A sum is returned exactly when every design with one run deleted keeps full column rank. -/
theorem pressSum_isSome_iff (y : Vec n Rat) :
    (pressSum D y).isSome ↔ ∀ i, FullRank (without (liftM e.cast X) i) := by
  simp only [D.retains_iff, pressSum]
  split <;> simp_all

/-- When run `i` can be left out, the shortcut is its error under the explicit refit. -/
theorem looError_eq (y : Vec n Rat) (i : Fin n) (lt : leverage D.inv.matrix (X i) < 1) :
    ∃ c, Refit (without (liftM e.cast X) i) (others (liftV e.cast y) i) c ∧
      e.cast (looError D y (D.coefficients y) i) = e.cast (y i) - dot (liftM e.cast X i) c := by
  have inv := gram_sound e X D.inv D.ok
  have lev : leverage (liftM e.cast D.inv.matrix) (liftM e.cast X i) =
      e.cast (leverage D.inv.matrix (X i)) := (cast_leverage e _ _).symm
  have hs : (1 - leverage (liftM e.cast D.inv.matrix) (liftM e.cast X i)) *
      e.cast (1 - leverage D.inv.matrix (X i))⁻¹ = 1 := by
    rw [lev, ← e.one, ← e.sub, ← e.mul, Rat.mul_inv_cancel _ (by grind)]
  have del := downdate_inverse inv hs
  refine ⟨_, least_squares del (others (liftV e.cast y) i), ?_⟩
  have error := press inv (beta_without del (liftV e.cast y))
  have fitted : mv (liftM e.cast X) (beta (liftM e.cast X) (liftM e.cast D.inv.matrix)
      (liftV e.cast y)) i = e.cast (dot (X i) (D.coefficients y).get) := by
    rw [D.get_coefficients, beta]
    change mv _ (mv _ (mv (liftM e.cast (tr X)) _)) i = _
    rw [← cast_mv, ← cast_mv, ← cast_mv]
    rfl
  rw [fitted] at error
  change _ = e.cast (y i) - _ at error
  rw [looError, e.mul, e.sub, ← error]
  change _ * (e.cast (y i) - _) * _ = _
  grind

/-- `pressSum` returns `s` exactly when every deleted problem has a unique least-squares fit and `s`
is the sum of the squared errors those fits make on the runs they never saw. -/
theorem pressSum_eq_some_iff (y : Vec n Rat) (s : Rat) :
    pressSum D y = some s ↔ ∃ c : Fin n → Vec p R,
      (∀ i, Refit (without (liftM e.cast X) i) (others (liftV e.cast y) i) (c i)) ∧
      e.cast s = total fun i => (e.cast (y i) - dot (liftM e.cast X i) (c i)) *
        (e.cast (y i) - dot (liftM e.cast X i) (c i)) := by
  have value (c : Fin n → Vec p R)
      (fits : ∀ i, Refit (without (liftM e.cast X) i) (others (liftV e.cast y) i) (c i)) :
      ∃ s', pressSum D y = some s' ∧ e.cast s' =
        total fun i => (e.cast (y i) - dot (liftM e.cast X i) (c i)) *
          (e.cast (y i) - dot (liftM e.cast X i) (c i)) := by
    have lt := fun i => (D.retains_iff e i).mp (fits i).fullRank
    refine ⟨_, by rw [pressSum, ite_eq_left lt], ?_⟩
    refine (cast_dot e _ _).trans (congrArg total (funext fun i => ?_))
    obtain ⟨b, fit, error⟩ := looError_eq D e y i (lt i)
    have eq : b = c i := (fits i b).2 (le_antisymm (fit (c i)).1 (fits i b).1)
    simp only [liftV]
    rw [error, eq]
  constructor
  · intro h
    have lt : ∀ i, leverage D.inv.matrix (X i) < 1 := by
      simp only [pressSum] at h
      split at h
      · assumption
      · cases h
    have each := fun i => looError_eq D e y i (lt i)
    obtain ⟨s', h', total⟩ := value (fun i => (each i).choose) fun i => (each i).choose_spec.1
    cases h.symm.trans h'
    exact ⟨_, fun i => (each i).choose_spec.1, total⟩
  · rintro ⟨c, fits, hs⟩
    obtain ⟨s', h, hs'⟩ := value c fits
    have eq := hs.trans hs'.symm
    rw [h, Rat.le_antisymm ((reflect_le e _ _).mp (le_of_eq eq))
      ((reflect_le e _ _).mp (le_of_eq eq.symm))]

/-- A refusal names a run and a direction: `B xᵢ` predicts one there and zero at every other run, so
the other runs say nothing about it. -/
theorem pressSum_eq_none_iff (y : Vec n Rat) :
    pressSum D y = none ↔ ∃ i, mv X (mv D.inv.matrix (X i)) = unit i := by
  have each (i) : mv X (mv D.inv.matrix (X i)) = unit i ↔ ¬leverage D.inv.matrix (X i) < 1 := by
    change hat X _ i = _ ↔ _
    rw [← leverage_one_iff_hat D.inverse i]
    have := leverage_le_one D.inverse i
    grind
  simp only [each, pressSum]
  split <;> simp_all

/-- A refusal is not caution: some run has a direction no other run measures, and least-squares fits
to the other runs miss it by any amount whatever. -/
theorem refusal_meaning (y : Vec n Rat) (h : pressSum D y = none) :
    ∃ i, let X' := liftM e.cast X
      (∃ u, u ≠ (fun _ => 0) ∧ mv (without X' i) u = fun _ => 0) ∧
      ∀ t, ∃ c, (∀ z, rss (without X' i) (others (liftV e.cast y) i) c ≤
        rss (without X' i) (others (liftV e.cast y) i) z) ∧ e.cast (y i) - dot (X' i) c = t := by
  obtain ⟨i, dir⟩ := (pressSum_eq_none_iff D y).mp h
  have inv := gram_sound e X D.inv D.ok
  have dir' : mv (liftM e.cast X) (mv (liftM e.cast D.inv.matrix) (liftM e.cast X i)) =
      unit i := by
    change mv _ (mv _ (liftV e.cast (X i))) = _
    rw [← cast_mv, ← cast_mv, dir]
    funext j
    simp only [liftV, unit]
    split
    · exact e.one
    · exact e.zero
  exact ⟨i, ⟨_, rank_witness dir'⟩, left_out_arbitrary inv (liftV e.cast y) dir'⟩

private theorem total_squares_zero (r : Vec n Rat) :
    (total fun i => r i * r i) = 0 ↔ ∀ i, r i = 0 := by
  constructor
  · exact fun h i => congrFun ((squares r).2 h) i
  · intro h
    have : r = fun _ => 0 := funext h
    subst this
    exact dot_zero _

/-- The sum is zero exactly when every run can be left out and the full fit passes through every
measurement. -/
theorem pressSum_eq_zero_iff (y : Vec n Rat) :
    pressSum D y = some 0 ↔
      (∀ i, FullRank (without X i)) ∧ mv X (beta X D.inv.matrix y) = y := by
  simp only [Linear.retains_iff D.inverse, pressSum]
  split
  · rename_i lt
    simp only [Option.some.injEq, total_squares_zero, lt, implies_true, true_and]
    constructor
    · intro h
      funext i
      have hi := h i
      have hs := Rat.mul_inv_cancel (1 - leverage D.inv.matrix (X i)) (by have := lt i; grind)
      rw [looError, D.get_coefficients] at hi
      change dot (X i) _ = _
      grind
    · intro h i
      have : dot (X i) (beta X D.inv.matrix y) = y i := congrFun h i
      rw [looError, D.get_coefficients, this]
      grind
  · rename_i lt
    simp [lt]

end
end Spike.Linear
