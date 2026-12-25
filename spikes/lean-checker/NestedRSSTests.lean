import Lean
import NestedRSS

open Lean.Grind Std Spike Spike.Linear

-- Fixture D: block b and factors a, c in {0,1}, iterated in the order b, a, c.
private def blk (i : Fin 8) : Nat := i.val / 4
private def fa (i : Fin 8) : Nat := i.val / 2 % 2
private def fc (i : Fin 8) : Nat := i.val % 2
private def sign (k : Nat) : Rat := if k = 1 then 1 else -1

/-- Columns: intercept, block, a, c. -/
def mainEffects : Mat 8 4 Rat := fun i j =>
  match j with
  | 0 => 1
  | 1 => blk i
  | 2 => fa i
  | 3 => fc i

/-- Point-and-block incidence: four (a,c) cells, then two blocks. Rank five in six columns. -/
def pointBlock : Mat 8 6 Rat := fun i j =>
  if (if j.val < 4 then 2 * fa i + fc i = j.val else blk i + 4 = j.val) then 1 else 0

def embed : Mat 6 4 Rat := fun j k =>
  match k with
  | 0 => if j.val < 4 then 1 else 0
  | 1 => if j.val = 5 then 1 else 0
  | 2 => if j.val = 2 ∨ j.val = 3 then 1 else 0
  | 3 => if j.val = 1 ∨ j.val = 3 then 1 else 0

def solveMain : Mat 4 8 Rat := fun k i =>
  match k with
  | 0 => (1 - sign (blk i) - sign (fa i) - sign (fc i)) / 8
  | 1 => sign (blk i) / 4
  | 2 => sign (fa i) / 4
  | 3 => sign (fc i) / 4

def solveCells : Mat 6 8 Rat := fun j i =>
  if j.val < 4 then pointBlock i j / 2 - 1/8 else pointBlock i j / 4

theorem design_nested : Factors mainEffects pointBlock embed := by
  unfold Factors
  decide +kernel

theorem main_solver : Factors (tr mainEffects) (gram mainEffects) solveMain := by
  unfold Factors
  decide +kernel

theorem cells_solver : Factors (tr pointBlock) (gram pointBlock) solveCells := by
  unfold Factors
  decide +kernel

/-- The incidence columns are dependent, so no Gram inverse exists for `pointBlock`. -/
theorem cells_deficient (B : Mat 6 6 Rat) : ¬RightInverse pointBlock B := by
  intro inv
  have h : mv pointBlock (fun j => if j.val < 4 then 1 else -1) =
      mv pointBlock (fun _ => 0) := by
    funext i
    revert i
    decide +kernel
  exact absurd (congrFun (injective inv h) 0) (by decide +kernel)

def interaction : Vec 8 Rat := fun i => sign (fa i) * sign (fc i)

private def hat {p : Nat} (X : Mat 8 p Rat) (G : Mat p 8 Rat) : Mat 8 8 Rat :=
  fun i j => dot (X i) (tr G j)

private theorem hat_gap : ∀ i j, hat pointBlock solveCells i j - hat mainEffects solveMain i j =
    interaction j * (interaction i * (1/8)) := by
  decide +kernel

section Universal
variable {R : Type} [CommRing R] [LE R] [LT R]
variable (e : Embedding R)

private theorem cast_solver {p : Nat} {X : Mat 8 p Rat} {G : Mat p 8 Rat}
    (h : Factors (tr X) (gram X) G) (y : Vec 8 R) :
    Normal (liftM e.cast X) y (mv (liftM e.cast G) y) := by
  apply solver_normal
  have := cast_factors e h
  rwa [cast_gram] at this

/-- On fixture D, for every real response, lack of fit is the squared a×c contrast over 8. -/
theorem design_increment (y : Vec 8 R) :
    let X := liftM e.cast mainEffects
    let Z := liftM e.cast pointBlock
    let w := liftV e.cast interaction
    rss X y (mv (liftM e.cast solveMain) y) =
      rss Z y (mv (liftM e.cast solveCells) y) + dot w y * dot w y * e.cast (1/8) := by
  intro X Z w
  rw [rss_decomposition (cast_factors e design_nested) (cast_solver e cells_solver y)]
  congr 1
  have fz : Factors (liftM e.cast (hat pointBlock solveCells)) Z (liftM e.cast solveCells) :=
    cast_factors e fun _ _ => rfl
  have fx : Factors (liftM e.cast (hat mainEffects solveMain)) X (liftM e.cast solveMain) :=
    cast_factors e fun _ _ => rfl
  have gap : lack X Z (mv (liftM e.cast solveMain) y) (mv (liftM e.cast solveCells) y) =
      fun i => w i * (e.cast (1/8) * dot w y) := by
    rw [lack, ← fz.fitted, ← fx.fitted]
    funext i
    refine (dot_diff _ _ y).symm.trans ?_
    have row : diff (liftM e.cast (hat pointBlock solveCells) i)
        (liftM e.cast (hat mainEffects solveMain) i) = fun j => w j * (w i * e.cast (1/8)) := by
      funext j
      have h := congrArg e.cast (hat_gap i j)
      rw [e.sub, e.mul, e.mul] at h
      exact h
    rw [row, dot_comm, dot_scale, dot_comm]
    grind
  have norm : dot w w * e.cast (1/8) = 1 := by
    rw [← cast_dot, ← e.mul, ← e.one]
    exact congrArg e.cast (by decide +kernel)
  rw [gap, dot_scale, dot_comm, dot_scale]
  grind

end Universal

-- Responses: decimal values, and the binary64 values stored for them.
def response (offset j : Nat) : Vec 8 Rat := fun i =>
  offset + (3 * blk i + 4 * fa i + 7 * fc i + j * (fa i * fc i) : Nat) / 10

def stored (bits : Nat) (y : Vec 8 Rat) : Vec 8 Rat := fun i =>
  ((y i * 2^bits + 1/2).floor : Rat) / 2^bits

def certificate (y : Vec 8 Rat) (r s : Rat) : Nested 4 6 :=
  ⟨embed, mv solveMain y, mv solveCells y, r, s, r - s⟩

def accepts (y : Vec 8 Rat) (r s : Rat) : Bool :=
  nestedCheck mainEffects pointBlock y (certificate y r s)

theorem additive_decimal : accepts (response 5000 0) 0 0 = true := by decide +kernel

theorem interaction_decimal : accepts (response 10000 2) (1/50) 0 = true := by decide +kernel

theorem additive_stored :
    accepts (stored 40 (response 5000 0)) (1/2^81) (3/2^83) = true := by decide +kernel

theorem interaction_stored :
    accepts (stored 39 (response 10000 2))
      (6044629098007175175865/302231454903657293676544) (1/2^79) = true := by decide +kernel

/-- The spacing used by `stored` is the binary64 spacing at these magnitudes, with no ties. -/
theorem stored_spacing :
    (∀ i, 2^12 ≤ response 5000 0 i ∧ response 5000 0 i < 2^13 ∧
      2^13 ≤ response 10000 2 i ∧ response 10000 2 i < 2^14) ∧
    (∀ i, (response 5000 0 i - stored 40 (response 5000 0) i) * 2^41 < 1 ∧
      -1 < (response 5000 0 i - stored 40 (response 5000 0) i) * 2^41 ∧
      (response 10000 2 i - stored 39 (response 10000 2) i) * 2^40 < 1 ∧
      -1 < (response 10000 2 i - stored 39 (response 10000 2) i) * 2^40) := by decide +kernel

private def inverse : Inverse 4 :=
  ⟨4, fun i j => if i = j then 2 else if i = 0 ∨ j = 0 then -1 else 0⟩

private def claim : Claim 4 :=
  let b := mv solveMain (response 10000 2)
  ⟨inverse, b, 1/50, 1/200, 1/2, b 2⟩

theorem fit_accepts :
    fit mainEffects (response 10000 2) .effect (unit 2) none claim = .accept := by decide +kernel

section Extensions
variable {R : Type} [CommRing R] [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]
variable (e : Embedding R)

theorem stored_extension :
    let y := stored 39 (response 10000 2)
    NestedResult e mainEffects pointBlock y
      (certificate y (6044629098007175175865/302231454903657293676544) (1/2^79)) :=
  nested_sound e _ _ _ _ interaction_stored

theorem fit_extension :
    let Z := liftM e.cast pointBlock
    let g := liftV e.cast (mv solveCells (response 10000 2))
    let d := lack (liftM e.cast mainEffects) Z (liftV e.cast claim.b) g
    e.cast (1/50) = rss Z (liftV e.cast (response 10000 2)) g + dot d d :=
  (fit_decomposition e _ _ _ _ _ claim (by rw [fit_accepts]; decide)
    (cast_factors e design_nested) (cast_normal e (solver_normal cells_solver _))).1

end Extensions

/-- No coefficients or embedding can certify zero residual with positive pure error. -/
theorem symptom_rejected (y : Vec 8 Rat) (c : Nested 4 6) (zero : c.residual = 0)
    (pos : 0 < c.pureError) : nestedCheck mainEffects pointBlock y c = false :=
  contradiction_rejected _ _ _ c (by rw [zero]; exact pos)

theorem wrong_total : accepts (response 10000 2) 0 0 = false := by decide +kernel

theorem wrong_embedding :
    nestedCheck mainEffects pointBlock (response 10000 2)
      {certificate (response 10000 2) (1/50) 0 with T := fun _ _ => 0} = false := by
  decide +kernel

theorem unfitted_coefficients :
    nestedCheck mainEffects pointBlock (response 10000 2)
      {certificate (response 10000 2) (1/50) 0 with b := fun _ => 0} = false := by
  decide +kernel

#guard accepts (response 10000 2) (1/50) 0
#guard rss mainEffects (response 10000 2) (mv solveMain (response 10000 2)) = 1/50
#guard dot interaction (response 10000 2) = 2/5

open Lean in
run_elab do
  for thm in [``rss_decomposition, ``residual_orthogonal, ``residual_lack_orthogonal,
      ``lack_orthogonal, ``nested_projection, ``total_decomposition, ``increment_nonneg,
      ``rss_eq_iff, ``pure_lt_iff, ``zero_rss, ``Normal.minimal, ``Normal.fitted_unique,
      ``Normal.eq_beta, ``solver_normal, ``nested_sound, ``contradiction_rejected,
      ``fit_decomposition, ``design_nested, ``cells_deficient, ``design_increment,
      ``additive_decimal, ``interaction_decimal, ``additive_stored, ``interaction_stored,
      ``stored_spacing, ``fit_accepts, ``stored_extension, ``fit_extension, ``symptom_rejected, ``wrong_total, ``wrong_embedding,
      ``unfitted_coefficients] do
    let axs ← collectAxioms thm
    logInfo m!"{thm}: {axs}"
    for ax in axs do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{thm} depends on unexpected axiom {ax}"
