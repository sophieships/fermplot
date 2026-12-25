import Fit

open Lean.Grind Std
namespace Spike.Linear

section Algebra
variable {n p q : Nat} {R : Type} [CommRing R]
variable {X : Mat n p R} {Z : Mat n q R} {T : Mat q p R}
variable {y : Vec n R} {b : Vec p R} {g : Vec q R}

/-- `X = Z T`: each small-model column is a combination of large-model columns. -/
def Factors (X : Mat n p R) (Z : Mat n q R) (T : Mat q p R) : Prop :=
  ∀ i j, X i j = dot (Z i) (tr T j)

/-- The normal equations. `X` may be rank deficient, so `b` need not be unique. -/
def Normal (X : Mat n p R) (y : Vec n R) (b : Vec p R) : Prop :=
  ∀ j, dot (tr X j) (diff y (mv X b)) = 0

/-- The lack-of-fit vector: large-model fitted values minus small-model fitted values. -/
def lack (X : Mat n p R) (Z : Mat n q R) (b : Vec p R) (g : Vec q R) : Vec n R :=
  diff (mv Z g) (mv X b)

theorem Factors.fitted (h : Factors X Z T) (b : Vec p R) : mv X b = mv Z (mv T b) := by
  funext i
  change dot (X i) b = dot (Z i) (mv T b)
  rw [adjoint]
  congr 1
  funext j
  exact (h i j).trans (dot_comm _ _)

theorem Factors.self (X : Mat n p R) : Factors X X unit := by
  intro i j
  have h : tr (unit : Mat p p R) j = unit j := by
    funext k
    simp only [tr, unit, eq_comm]
  rw [h, dot_comm, dot_unit]

theorem Normal.orthogonal (h : Normal X y b) (c : Vec p R) :
    dot (diff y (mv X b)) (mv X c) = 0 := by
  rw [adjoint, show mv (tr X) (diff y (mv X b)) = fun _ => 0 from funext h, dot_zero]

theorem normal_iff : Normal X y b ↔ mv (gram X) b = mv (tr X) y := by
  have h : mv (tr X) (diff y (mv X b)) = diff (mv (tr X) y) (mv (gram X) b) := by
    rw [mv_diff, gram_action]
  constructor
  · intro hn
    funext j
    have hj := (congrFun h j).symm.trans (hn j)
    simp only [diff] at hj
    grind
  · intro hg j
    refine (congrFun h j).trans ?_
    rw [hg]
    simp only [diff]
    grind

theorem beta_normal {B : Mat p p R} (inv : RightInverse X B) (y : Vec n R) :
    Normal X y (beta X B y) :=
  normal_iff.mpr (inv _)

theorem Normal.eq_beta {B : Mat p p R} (h : Normal X y b) (inv : RightInverse X B) :
    b = beta X B y :=
  unique_solution inv ((normal_iff.mp h).trans (inv _).symm)

/-- A matrix `G` with `XᵀX G = Xᵀ` solves the normal equations for every response. -/
theorem solver_normal {G : Mat p n R} (h : Factors (tr X) (gram X) G) (y : Vec n R) :
    Normal X y (mv G y) :=
  normal_iff.mpr (h.fitted y).symm

private theorem pythagoras (w x z : Vec n R) (hw : diff w z = x) (h : dot x z = 0) :
    dot w w = dot x x + dot z z := by
  have h1 := dot_diff w z x
  have h2 := dot_diff w z w
  have h3 := dot_diff w z z
  rw [hw] at h1 h2 h3
  have := dot_comm w x
  have := dot_comm w z
  have := dot_comm z x
  grind

/-- The large-model residual is orthogonal to every vector the small model can fit. -/
theorem residual_orthogonal (nest : Factors X Z T) (large : Normal Z y g) (c : Vec p R) :
    dot (diff y (mv Z g)) (mv X c) = 0 := by
  rw [nest.fitted, large.orthogonal]

theorem residual_lack_orthogonal (nest : Factors X Z T) (large : Normal Z y g) (b : Vec p R) :
    dot (diff y (mv Z g)) (lack X Z b g) = 0 := by
  rw [lack, nest.fitted, ← mv_diff, large.orthogonal]

/-- The decomposition holds at every small-model coefficient vector, not only the fitted one. -/
theorem rss_decomposition (nest : Factors X Z T) (large : Normal Z y g) (b : Vec p R) :
    rss X y b = rss Z y g + dot (lack X Z b g) (lack X Z b g) := by
  refine pythagoras _ _ _ ?_ (residual_lack_orthogonal nest large b)
  funext i
  simp only [diff, lack]
  grind

theorem lack_orthogonal (nest : Factors X Z T) (small : Normal X y b) (large : Normal Z y g)
    (c : Vec p R) : dot (lack X Z b g) (mv X c) = 0 := by
  have h : lack X Z b g = diff (diff y (mv X b)) (diff y (mv Z g)) := by
    funext i
    simp only [diff, lack]
    grind
  rw [h, dot_diff, small.orthogonal, residual_orthogonal nest large]
  grind

/-- Fitting the small model to the large fitted values reproduces the small fit. -/
theorem nested_projection (nest : Factors X Z T) (small : Normal X y b) (large : Normal Z y g) :
    Normal X (mv Z g) b := by
  intro j
  have hu : mv X (unit j) = tr X j := by
    funext i
    exact (dot_comm _ _).trans (dot_unit j (X i))
  rw [dot_comm, ← hu]
  exact lack_orthogonal nest small large _

theorem total_decomposition (nest : Factors X Z T) (small : Normal X y b)
    (large : Normal Z y g) :
    dot y y = rss Z y g + dot (lack X Z b g) (lack X Z b g) + dot (mv X b) (mv X b) := by
  rw [← rss_decomposition nest large b]
  exact pythagoras _ _ _ rfl (small.orthogonal b)

private theorem diff_zero {u v : Vec n R} : (diff u v = fun _ => 0) ↔ v = u := by
  constructor
  · intro h
    funext i
    have := congrFun h i
    simp only [diff] at this
    grind
  · rintro rfl
    funext i
    simp only [diff]
    grind

end Algebra

section Order
variable {n p q : Nat} {R : Type} [CommRing R]
variable [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]
variable {X : Mat n p R} {Z : Mat n q R} {T : Mat q p R}
variable {y : Vec n R} {b : Vec p R} {g : Vec q R}

theorem square_zero_iff (x : Vec n R) : dot x x = 0 ↔ x = fun _ => 0 :=
  ⟨(squares x).2, fun h => by rw [h, dot_zero]⟩

theorem increment_nonneg (nest : Factors X Z T) (large : Normal Z y g) (b : Vec p R) :
    0 ≤ rss X y b - rss Z y g := by
  have := (squares (lack X Z b g)).1
  have := rss_decomposition nest large b
  grind

theorem pure_le (nest : Factors X Z T) (large : Normal Z y g) (b : Vec p R) :
    rss Z y g ≤ rss X y b := by
  have := increment_nonneg nest large b
  grind

theorem rss_eq_iff (nest : Factors X Z T) (large : Normal Z y g) (b : Vec p R) :
    rss X y b = rss Z y g ↔ mv X b = mv Z g := by
  rw [← diff_zero, ← lack, ← square_zero_iff]
  have := rss_decomposition nest large b
  constructor <;> intro <;> grind

theorem pure_lt_iff (nest : Factors X Z T) (large : Normal Z y g) (b : Vec p R) :
    rss Z y g < rss X y b ↔ mv X b ≠ mv Z g := by
  rw [ne_eq, ← rss_eq_iff nest large b]
  have := pure_le nest large b
  constructor <;> intro <;> grind

theorem zero_rss (nest : Factors X Z T) (large : Normal Z y g) (zero : rss X y b = 0) :
    rss Z y g = 0 ∧ mv X b = y ∧ mv Z g = y := by
  have hp := (squares (diff y (mv Z g))).1
  have hl := pure_le nest large b
  change 0 ≤ rss Z y g at hp
  have hz : rss Z y g = 0 := by grind
  exact ⟨hz, diff_zero.mp ((squares _).2 zero), diff_zero.mp ((squares _).2 hz)⟩

theorem Normal.minimal (h : Normal X y b) (c : Vec p R) :
    rss X y b ≤ rss X y c ∧ (rss X y c = rss X y b ↔ mv X c = mv X b) :=
  ⟨pure_le (.self X) h c, rss_eq_iff (.self X) h c⟩

theorem Normal.fitted_unique {c : Vec p R} (hb : Normal X y b) (hc : Normal X y c) :
    mv X b = mv X c :=
  (hc.minimal b).2.mp (le_antisymm (hb.minimal c).1 (hc.minimal b).1)

end Order

section Checker
variable {n p q : Nat}

structure Nested (p q : Nat) where
  T : Mat q p Rat
  b : Vec p Rat
  g : Vec q Rat
  residual : Rat
  pureError : Rat
  lackOfFit : Rat

def nestedCheck (X : Mat n p Rat) (Z : Mat n q Rat) (y : Vec n Rat) (c : Nested p q) : Bool :=
  decide ((∀ i j, X i j = dot (Z i) (tr c.T j)) ∧
    (∀ j, dot (tr X j) (diff y (mv X c.b)) = 0) ∧
    (∀ j, dot (tr Z j) (diff y (mv Z c.g)) = 0) ∧
    c.residual = rss X y c.b ∧ c.pureError = rss Z y c.g ∧
    c.lackOfFit = c.residual - c.pureError)

variable {R : Type} [CommRing R] [LE R] [LT R] (e : Embedding R)

theorem cast_factors {X : Mat n p Rat} {Z : Mat n q Rat} {T : Mat q p Rat}
    (h : Factors X Z T) : Factors (liftM e.cast X) (liftM e.cast Z) (liftM e.cast T) :=
  fun i j => (congrArg e.cast (h i j)).trans (cast_dot e _ _)

theorem cast_rss (X : Mat n p Rat) (y : Vec n Rat) (b : Vec p Rat) :
    e.cast (rss X y b) = rss (liftM e.cast X) (liftV e.cast y) (liftV e.cast b) := by
  rw [rss, cast_dot, cast_diff, cast_mv]
  rfl

theorem cast_normal {X : Mat n p Rat} {y : Vec n Rat} {b : Vec p Rat} (h : Normal X y b) :
    Normal (liftM e.cast X) (liftV e.cast y) (liftV e.cast b) := by
  intro j
  have hj := congrArg e.cast (h j)
  rw [cast_dot, cast_diff, cast_mv, e.zero] at hj
  exact hj

variable [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

/-- What an accepted certificate means in any ordered extension of the rationals. -/
def NestedResult (X : Mat n p Rat) (Z : Mat n q Rat) (y : Vec n Rat) (c : Nested p q) : Prop :=
  let A := liftM e.cast X
  let L := liftM e.cast Z
  let Y := liftV e.cast y
  let b := liftV e.cast c.b
  let g := liftV e.cast c.g
  let d := lack A L b g
  e.cast c.residual = rss A Y b ∧ (∀ u, rss A Y b ≤ rss A Y u) ∧
    e.cast c.pureError = rss L Y g ∧ (∀ u, rss L Y g ≤ rss L Y u) ∧
    e.cast c.lackOfFit = dot d d ∧
    e.cast c.residual = e.cast c.pureError + e.cast c.lackOfFit ∧
    (∀ u, dot (diff Y (mv L g)) (mv L u) = 0) ∧ (∀ u, dot d (mv A u) = 0) ∧
    0 ≤ e.cast c.lackOfFit ∧ (e.cast c.lackOfFit = 0 ↔ mv A b = mv L g) ∧
    (e.cast c.residual = 0 → e.cast c.pureError = 0)

theorem nested_sound (X : Mat n p Rat) (Z : Mat n q Rat) (y : Vec n Rat) (c : Nested p q)
    (ok : nestedCheck X Z y c) : NestedResult e X Z y c := by
  obtain ⟨hT, hb, hg, hr, hp, hl⟩ := _root_.of_decide_eq_true ok
  have nest := cast_factors e hT
  have small := cast_normal e hb
  have large := cast_normal e hg
  have r := (congrArg e.cast hr).trans (cast_rss e X y c.b)
  have s := (congrArg e.cast hp).trans (cast_rss e Z y c.g)
  have l := congrArg e.cast hl
  rw [e.sub, r, s] at l
  have split := rss_decomposition nest large (liftV e.cast c.b)
  have same := rss_eq_iff nest large (liftV e.cast c.b)
  refine ⟨r, fun u => (small.minimal u).1, s, fun u => (large.minimal u).1, by grind,
    by grind, large.orthogonal, lack_orthogonal nest small large, ?_, ?_, ?_⟩
  · rw [l]
    exact increment_nonneg nest large _
  · rw [← same, l]
    constructor <;> intro <;> grind
  · rw [r, s]
    exact fun h => (zero_rss nest large h).1

theorem contradiction_rejected (X : Mat n p Rat) (Z : Mat n q Rat) (y : Vec n Rat)
    (c : Nested p q) (bad : c.residual < c.pureError) : nestedCheck X Z y c = false := by
  apply Bool.eq_false_iff.mpr
  intro ok
  obtain ⟨_, _, _, _, _, hs, _, _, hn, _⟩ := nested_sound rationals X Z y c ok
  change c.residual = c.pureError + c.lackOfFit at hs
  change 0 ≤ c.lackOfFit at hn
  grind

/-- An accepted `fit` splits its reported residual against any larger model. -/
theorem fit_decomposition (X : Mat n p Rat) (y : Vec n Rat) (kind : Target) (x : Vec p Rat)
    (l : Option Threshold) (c : Claim p) (ok : fit X y kind x l c ≠ .reject)
    {Z : Mat n q R} {T : Mat q p R} {g : Vec q R}
    (nest : Factors (liftM e.cast X) Z T) (large : Normal Z (liftV e.cast y) g) :
    let d := lack (liftM e.cast X) Z (liftV e.cast c.b) g
    e.cast c.residual = rss Z (liftV e.cast y) g + dot d d ∧
    (∀ u, dot d (mv (liftM e.cast X) u) = 0) ∧
    rss Z (liftV e.cast y) g ≤ e.cast c.residual ∧
    (e.cast c.residual = 0 → rss Z (liftV e.cast y) g = 0) := by
  obtain ⟨_, _, _, inv, _, hb, _, hr, _⟩ := fit_sound e X y kind x l c ok
  have small : Normal (liftM e.cast X) (liftV e.cast y) (liftV e.cast c.b) := by
    rw [hb]
    exact beta_normal inv _
  rw [hr]
  exact ⟨rss_decomposition nest large _, lack_orthogonal nest small large,
    pure_le nest large _, fun h => (zero_rss nest large h).1⟩

end Checker
end Spike.Linear
