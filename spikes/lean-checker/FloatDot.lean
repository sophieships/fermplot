import FloatStep
import RowNorm

namespace Spike.Linear
open Nearest
open Reduction

private theorem total_abs {p : Nat} {f g : Vec p Rat} (h : ∀ j, (f j).abs ≤ g j) :
    (total f).abs ≤ total g := by
  induction p with
  | zero => exact Rat.le_refl
  | succ p ih =>
    have h0 := h 0
    have h1 := ih fun j => h j.succ
    simp only [total]
    rw [rat_abs_le] at *
    grind

private theorem budget_mono {p : Nat} {S T : Rat} (h : S ≤ T) : budget p S ≤ budget p T := by
  have h0 : (0 : Rat) ≤ p := Rat.natCast_nonneg
  exact Rat.mul_le_mul_of_nonneg_left (by rw [roundoff]; grind) (by grind)

/-- The binary64 radius `c * (m + min)` exceeds both error budgets and the final rounding. -/
private theorem radius_covers {p : Nat} (hp : p ≤ 32) {S m c n r : Rat} (hS : 0 ≤ S)
    (hc : 2 * (p + 4) * roundoff ≤ c) (fm : Finite64 m) (hm : S - budget p S ≤ m)
    (h1 : nearest64 (m + smallestNormal) n) (h2 : nearest64 (c * n) r) :
    0 ≤ budget p S ∧ 0 ≤ r ∧
      2 * budget p S + roundoff * (S + budget p S) ≤ (1 - roundoff) * r := by
  have hP : (p : Rat) ≤ 32 := Rat.natCast_le_natCast.2 hp
  have h0 : (0 : Rat) ≤ p := Rat.natCast_nonneg
  have hu := underflow_pos
  have hN := roundoff_smallestNormal
  have fN : Finite64 smallestNormal := (finite_iff _).2 ⟨4503599627370496, 0, by decide, by decide,
    by rw [smallestNormal, Rat.intCast_ofNat]⟩
  have h1 := nearest64_add fm fN h1
  have h2 := nearest64_close h2
  have hT : underflow ≤ roundoff * S + underflow := by
    have := Rat.mul_nonneg (show 0 ≤ roundoff by decide +kernel) hS
    grind
  have huS : roundoff * S ≤ roundoff * S + underflow := by grind
  rw [budget] at *
  generalize hTe : roundoff * S + underflow = T at *
  have a1 := Rat.mul_le_mul_of_nonneg_right hP (show 0 ≤ T by grind)
  have a2 := Rat.mul_le_mul_of_nonneg_right h0 (show 0 ≤ T by grind)
  have k1 : T * (1 - 1/1099511627776) ≤ roundoff * (m + smallestNormal) := by
    rw [roundoff] at *
    grind
  have k2 : T * (1 - 1/549755813888) ≤ roundoff * n := by
    have := abs_cases (m + smallestNormal)
    rw [rat_abs_le] at h1
    rw [roundoff] at *
    grind
  have hn : 0 ≤ n := by rw [roundoff] at k2; grind
  have k3 := Rat.mul_le_mul_of_nonneg_right hc hn
  have k4 := Rat.mul_le_mul_of_nonneg_left k2 (show (0 : Rat) ≤ 2 * (p + 4) by grind)
  have k5 : 2 * (p * T) + 8 * T - T / 1073741824 ≤ c * n := by grind
  have hz := abs_cases (c * n)
  generalize c * n = z at *
  rw [rat_abs_le] at h2
  clear k3 k4 hm h1 k1 k2 hTe hN
  rw [roundoff] at *
  refine ⟨?_, ?_, ?_⟩ <;> grind

private theorem left_end {s σ S E r y : Rat} (hs : (s - σ).abs ≤ E) (hσ : σ.abs ≤ S)
    (fs : Finite64 s) (fr : Finite64 r) (hE : 0 ≤ E) (_ : 0 ≤ r)
    (hr : 2 * E + roundoff * (S + E) ≤ (1 - roundoff) * r) (ok : nearest64 (s - r) y) :
    y ≤ σ - E := by
  have h := nearest64_sub fs fr ok
  have := abs_cases (s - r)
  rw [rat_abs_le] at *
  rw [roundoff] at *
  grind

private theorem right_end {s σ S E r y : Rat} (hs : (s - σ).abs ≤ E) (hσ : σ.abs ≤ S)
    (fs : Finite64 s) (fr : Finite64 r) (hE : 0 ≤ E) (_ : 0 ≤ r)
    (hr : 2 * E + roundoff * (S + E) ≤ (1 - roundoff) * r) (ok : nearest64 (s + r) y) :
    σ + E ≤ y := by
  have h := nearest64_add fs fr ok
  have := abs_cases (s + r)
  rw [rat_abs_le] at *
  rw [roundoff] at *
  grind

section Enclosure
variable {p : Nat} (w lo hi : Vec p Rat)

def leastTerm : Vec p Rat := fun j => min (w j * lo j) (w j * hi j)
def greatestTerm : Vec p Rat := fun j => max (w j * lo j) (w j * hi j)
def sizeTerm : Vec p Rat := fun j => max (w j * lo j).abs (w j * hi j).abs

/-- One row of `_projections` in `equipment_bounds.py`. The three sums can use any order. The
published ends can lie further out, as after `nextafter`. -/
structure Projection (c L U : Rat) where
  (a b : Vec p Rat)
  (lowTree highTree sizeTree : Reduction p)
  (low high size shifted radius left right : Rat)
  products : ∀ j, nearest64 (w j * lo j) (a j) ∧ nearest64 (w j * hi j) (b j)
  covers : lowTree.Covers ∧ highTree.Covers ∧ sizeTree.Covers
  lowSum : Runs (leastTerm w lo hi) (fun j => min (a j) (b j)) lowTree low
  highSum : Runs (greatestTerm w lo hi) (fun j => max (a j) (b j)) highTree high
  sizeSum : Runs (sizeTerm w lo hi) (fun j => max (a j).abs (b j).abs) sizeTree size
  shift : nearest64 (size + smallestNormal) shifted
  scale : nearest64 (c * shifted) radius
  leftEnd : nearest64 (low - radius) left ∧ L ≤ left
  rightEnd : nearest64 (high + radius) right ∧ right ≤ U

private theorem finite_abs {x : Rat} (h : Finite64 x) : Finite64 x.abs := by
  rcases abs_cases x with ⟨-, e⟩ | ⟨-, e⟩ <;> rw [e]
  · exact h
  · exact finite_neg h

private theorem rounded_terms {a b : Vec p Rat}
    (h : ∀ j, nearest64 (w j * lo j) (a j) ∧ nearest64 (w j * hi j) (b j)) :
    Rounded (leastTerm w lo hi) (fun j => min (a j) (b j)) ∧
    Rounded (greatestTerm w lo hi) (fun j => max (a j) (b j)) ∧
    Rounded (sizeTerm w lo hi) (fun j => max (a j).abs (b j).abs) := by
  have hu := underflow_pos
  refine ⟨fun j => ?_, fun j => ?_, fun j => ?_⟩ <;>
    obtain ⟨ha, hb⟩ := h j <;>
    have fa := nearest64_finite ha <;> have fb := nearest64_finite hb <;>
    have ea := nearest64_close ha <;> have eb := nearest64_close hb <;>
    simp only [leastTerm, greatestTerm, sizeTerm] <;>
    generalize w j * lo j = x at * <;> generalize w j * hi j = y at * <;>
    generalize a j = a at * <;> generalize b j = b at * <;>
    have hx := abs_cases x <;> have hy := abs_cases y <;> rw [rat_abs_le] at ea eb ⊢
  · refine ⟨by rw [Rat.min_def]; split <;> assumption, ?_⟩
    have := abs_cases (min x y)
    rw [roundoff] at *
    grind
  · refine ⟨by rw [Rat.max_def]; split <;> assumption, ?_⟩
    have := abs_cases (max x y)
    rw [roundoff] at *
    grind
  · refine ⟨by rw [Rat.max_def]; split <;> exact finite_abs ‹_›, ?_⟩
    have := abs_cases a
    have := abs_cases b
    have := abs_cases (max x.abs y.abs)
    rw [roundoff] at *
    grind

private theorem box_term {w lo hi x : Rat} (h : lo ≤ x ∧ x ≤ hi) :
    min (w * lo) (w * hi) ≤ w * x ∧ w * x ≤ max (w * lo) (w * hi) ∧
      (w * x).abs ≤ max (w * lo).abs (w * hi).abs := by
  have key : w * lo ≤ w * x ∧ w * x ≤ w * hi ∨ w * hi ≤ w * x ∧ w * x ≤ w * lo := by
    rcases Rat.le_total (a := 0) (b := w) with hw | hw
    · exact .inl ⟨Rat.mul_le_mul_of_nonneg_left h.1 hw, Rat.mul_le_mul_of_nonneg_left h.2 hw⟩
    · have h1 := Rat.mul_le_mul_of_nonneg_left h.1 (show 0 ≤ -w by grind)
      have h2 := Rat.mul_le_mul_of_nonneg_left h.2 (show 0 ≤ -w by grind)
      right
      grind
  have := abs_cases (w * lo)
  have := abs_cases (w * hi)
  have := abs_cases (w * x)
  grind

variable {w lo hi}

/-- The published ends enclose every value within the error budget of the exact product, for every
row in the box. Production uses `c = 8(p + 4)u`. A quarter of that is enough. -/
theorem projection_sound (hp : p ≤ 32) {c L U : Rat} (hc : 2 * (p + 4) * roundoff ≤ c)
    (run : Projection w lo hi c L U) {x : Vec p Rat} (hx : ∀ j, lo j ≤ x j ∧ x j ≤ hi j) {v : Rat}
    (hv : (v - dot w x).abs ≤ budget p (total fun j => (w j * x j).abs)) : L ≤ v ∧ v ≤ U := by
  obtain ⟨r1, r2, r3⟩ := rounded_terms w lo hi run.products
  obtain ⟨c1, c2, c3⟩ := run.covers
  obtain ⟨f1, e1⟩ := reduction_budget hp r1 c1 run.lowSum
  obtain ⟨f2, e2⟩ := reduction_budget hp r2 c2 run.highSum
  obtain ⟨f3, e3⟩ := reduction_budget hp r3 c3 run.sizeSum
  have size (j : Fin p) : (leastTerm w lo hi j).abs ≤ sizeTerm w lo hi j ∧
      (greatestTerm w lo hi j).abs ≤ sizeTerm w lo hi j ∧
      (sizeTerm w lo hi j).abs ≤ sizeTerm w lo hi j := by
    simp only [leastTerm, greatestTerm, sizeTerm]
    generalize w j * lo j = x
    generalize w j * hi j = y
    have := abs_cases x
    have := abs_cases y
    have := abs_cases (min x y)
    have := abs_cases (max x y)
    have := abs_cases (max x.abs y.abs)
    grind
  have s1 := total_abs fun j => (size j).1
  have s2 := total_abs fun j => (size j).2.1
  have s3 := total_abs fun j => (size j).2.2
  have b1 := Rat.le_trans e1 (budget_mono (total_mono fun j => (size j).1))
  have b2 := Rat.le_trans e2 (budget_mono (total_mono fun j => (size j).2.1))
  have b3 := Rat.le_trans e3 (budget_mono (total_mono fun j => (size j).2.2))
  have bv := Rat.le_trans hv (budget_mono (total_mono fun j => (box_term (w := w j) (hx j)).2.2))
  have t1 : total (leastTerm w lo hi) ≤ dot w x := total_mono fun j => (box_term (hx j)).1
  have t2 : dot w x ≤ total (greatestTerm w lo hi) := total_mono fun j => (box_term (hx j)).2.1
  change (v - dot w x).abs ≤ budget p (total (sizeTerm w lo hi)) at bv
  obtain ⟨hE, h0, hr⟩ := radius_covers hp (Rat.le_trans Rat.abs_nonneg s3) hc f3
    (by rw [rat_abs_le] at b3; grind) run.shift run.scale
  have l := left_end b1 s1 f1 (nearest64_finite run.scale) hE h0 hr run.leftEnd.1
  have r := right_end b2 s2 f2 (nearest64_finite run.scale) hE h0 hr run.rightEnd.1
  have := run.leftEnd.2
  have := run.rightEnd.2
  rw [rat_abs_le] at bv
  grind

/-- Exact, reordered or fused, and correctly rounded evaluations all lie between the ends. -/
theorem projection_values (hp : 0 < p ∧ p ≤ 32) {c L U : Rat} (hc : 2 * (p + 4) * roundoff ≤ c)
    (run : Projection w lo hi c L U) {x : Vec p Rat} (hx : ∀ j, lo j ≤ x j ∧ x j ≤ hi j) :
    (L ≤ dot w x ∧ dot w x ≤ U) ∧
    (∀ g t v, (∀ j, nearest64 (w j * x j) (g j)) → t.Covers →
      Runs (fun j => w j * x j) g t v → L ≤ v ∧ v ≤ U) ∧
    ∀ v, nearest64 (dot w x) v → L ≤ v ∧ v ≤ U := by
  have hu := underflow_pos
  have hS : (dot w x).abs ≤ total fun j => (w j * x j).abs := total_abs fun _ => Rat.le_refl
  have h1 : (1 : Rat) ≤ p := Rat.natCast_le_natCast.2 hp.1
  have hT : roundoff * (dot w x).abs + underflow ≤
      roundoff * (total fun j => (w j * x j).abs) + underflow := by rw [roundoff]; grind
  have h0 : 0 ≤ roundoff * (dot w x).abs := Rat.mul_nonneg (by decide +kernel) Rat.abs_nonneg
  have hb := Rat.mul_le_mul_of_nonneg_right (show (1 : Rat) ≤ p + 1/1024 by grind)
    (Rat.le_trans (by grind) hT)
  rw [Rat.one_mul] at hb
  refine ⟨projection_sound hp.2 hc run hx ?_, fun g t v hg cover h => ?_, fun v h => ?_⟩
  · rw [Rat.sub_self, Rat.abs_zero, budget]
    grind
  · exact projection_sound hp.2 hc run hx
      (reduction_budget hp.2 (fun j => ⟨nearest64_finite (hg j), nearest64_close (hg j)⟩) cover h).2
  · exact projection_sound hp.2 hc run hx (Rat.le_trans (nearest64_close h) (Rat.le_trans hT hb))

/-- The leverage bound `norm2 + c * (norm2 + min)` from `PredictionSurface.passes`. -/
structure SquaredNorm (m : Vec p Rat) (c H : Rat) where
  (square : Vec p Rat)
  (tree : Reduction p)
  (norm2 shifted radius value : Rat)
  squares : ∀ k, nearest64 (m k * m k) (square k)
  covers : tree.Covers
  sum : Runs (fun k => m k * m k) square tree norm2
  shift : nearest64 (norm2 + smallestNormal) shifted
  scale : nearest64 (c * shifted) radius
  last : nearest64 (norm2 + radius) value ∧ value ≤ H

/-- The bound covers the exact squared norm and its evaluation in any order. Production uses
`c = 8(p + 2)u`. -/
theorem norm_sound (hp : p ≤ 32) {m y : Vec p Rat} {c H : Rat} (hc : 2 * (p + 4) * roundoff ≤ c)
    (run : SquaredNorm m c H) (hy : ∀ k, (y k).abs ≤ m k) :
    dot y y ≤ H ∧ ∀ g t v, (∀ k, nearest64 (y k * y k) (g k)) → t.Covers →
      Runs (fun k => y k * y k) g t v → v ≤ H := by
  have rounds {z g : Vec p Rat} (h : ∀ k, nearest64 (z k * z k) (g k)) :
      Rounded (fun k => z k * z k) g := fun k => ⟨nearest64_finite (h k), nearest64_close (h k)⟩
  have sq (z : Vec p Rat) : (fun k => (z k * z k).abs) = fun k => z k * z k := by
    funext k
    exact Rat.abs_of_nonneg (square_nonneg _)
  have le : dot y y ≤ dot m m := total_mono fun k => by
    have := abs_cases (y k)
    have := Rat.mul_nonneg (show 0 ≤ m k - y k by grind) (show 0 ≤ m k + y k by grind)
    grind
  have h0 : 0 ≤ dot y y := (squares y).1
  obtain ⟨f, e⟩ := reduction_budget hp (rounds run.squares) run.covers run.sum
  rw [sq] at e
  change (_ - dot m m).abs ≤ budget p (dot m m) at e
  have hS := Rat.le_trans h0 le
  obtain ⟨hE, hr0, hr⟩ := radius_covers hp hS hc f (by rw [rat_abs_le] at e; grind) run.shift run.scale
  have h := right_end e (by rw [Rat.abs_of_nonneg hS]; exact Rat.le_refl) f
    (nearest64_finite run.scale) hE hr0 hr run.last.1
  have := run.last.2
  refine ⟨by grind, fun g t v hg cover hv => ?_⟩
  have e := (reduction_budget hp (rounds hg) cover hv).2
  rw [sq] at e
  change (_ - dot y y).abs ≤ budget p (dot y y) at e
  have := budget_mono (p := p) le
  rw [rat_abs_le] at e
  grind

end Enclosure

/-- `4 * (len(row) + 4) * sys.float_info.epsilon`. -/
def projectionRadius (p : Nat) : Rat := 4 * (p + 4) * (2 * roundoff)

/-- `4 * (len(row) + 2) * sys.float_info.epsilon`. -/
def normRadius (p : Nat) : Rat := 4 * (p + 2) * (2 * roundoff)

theorem production_radii (p : Nat) :
    2 * (p + 4) * roundoff ≤ projectionRadius p ∧ 2 * (p + 4) * roundoff ≤ normRadius p := by
  have : (0 : Rat) ≤ p := Rat.natCast_nonneg
  rw [projectionRadius, normRadius, roundoff]
  constructor <;> grind

/-- With at most 32 columns, any order of a binary64 dot product has forward error below
`3.553e-15 Σ|wⱼ xⱼ| + 33 · 2⁻¹⁰⁷⁵`. -/
theorem dot_error {p : Nat} (hp : p ≤ 32) {w x g : Vec p Rat}
    (products : ∀ j, nearest64 (w j * x j) (g j)) {t : Reduction p} (cover : t.Covers) {v : Rat}
    (run : Runs (fun j => w j * x j) g t v) :
    (v - dot w x).abs ≤
      3553 / 1000000000000000000 * (total fun j => (w j * x j).abs) + 33 * underflow := by
  have h := (reduction_budget hp
    (fun j => ⟨nearest64_finite (products j), nearest64_close (products j)⟩) cover run).2
  have hP : (p : Rat) ≤ 32 := Rat.natCast_le_natCast.2 hp
  have hS : 0 ≤ total fun j => (w j * x j).abs :=
    Rat.le_trans Rat.abs_nonneg (total_abs (f := fun j => w j * x j) fun _ => Rat.le_refl)
  have hu := underflow_pos
  refine Rat.le_trans h ?_
  have := Rat.mul_le_mul_of_nonneg_right (show (p : Rat) + 1/1024 ≤ 32 + 1/1024 by grind)
    (show 0 ≤ roundoff * (total fun j => (w j * x j).abs) + underflow by rw [roundoff]; grind)
  rw [budget]
  rw [roundoff] at *
  grind

/-- When production's leverage bound for a box is `H`, the exact leverage through the stored factor
and every binary64 evaluation of `sum(square(row @ r_inv))` are at most `H` throughout the box. -/
theorem leverage_sound {p : Nat} (hp : 0 < p ∧ p ≤ 32) {W : Mat p p Rat} {lo hi L U : Vec p Rat}
    {H : Rat} (rows : ∀ k, Projection (W k) lo hi (projectionRadius p) (L k) (U k))
    (norm : SquaredNorm (fun k => max (L k).abs (U k).abs) (normRadius p) H)
    {x : Vec p Rat} (hx : ∀ j, lo j ≤ x j ∧ x j ≤ hi j) :
    dot (mv W x) (mv W x) ≤ H ∧ ∀ z : Vec p Rat,
      (∀ k, ∃ g t, (∀ j, nearest64 (W k j * x j) (g j)) ∧ t.Covers ∧
        Runs (fun j => W k j * x j) g t (z k)) →
      ∀ g t v, (∀ k, nearest64 (z k * z k) (g k)) → t.Covers →
        Runs (fun k => z k * z k) g t v → v ≤ H := by
  have peak {k : Fin p} {y : Rat} (h : L k ≤ y ∧ y ≤ U k) :
      y.abs ≤ max (L k).abs (U k).abs := by
    have := abs_cases (L k)
    have := abs_cases (U k)
    have := abs_cases y
    grind
  have all (k : Fin p) := projection_values hp (production_radii p).1 (rows k) hx
  have hc := (production_radii p).2
  exact ⟨(norm_sound hp.2 hc norm fun k => peak (all k).1).1, fun z hz =>
    (norm_sound hp.2 hc norm fun k => let ⟨g, t, h1, h2, h3⟩ := hz k
      peak ((all k).2.1 g t (z k) h1 h2 h3)).2⟩

section Controls

example : roundoff = 1/2^53 ∧ underflow = 1/2^1075 ∧ smallestNormal = 1/2^1022 := by
  decide +kernel

/-- The relative constant `u / (1 + u)` is attained. -/
example : nearest64 (1 + roundoff) 1 ∧
    9007199254740993 * (1 - (1 + roundoff)).abs = (1 + roundoff).abs := by decide +kernel

/-- A product can vanish, so a purely relative model is false. -/
example : nearest64 (1/2^538 * (1/2^538)) 0 ∧
    ¬ (0 - 1/2^538 * (1/2^538) : Rat).abs ≤ roundoff * (1/2^538 * (1/2^538) : Rat).abs := by
  decide +kernel

/-- The coefficients of both radii are exact in binary64 for every supported width. -/
example : ∀ p : Fin 33, nearest64 (projectionRadius p) (projectionRadius p) ∧
    nearest64 (normRadius p) (normRadius p) := by decide +kernel

private def spread {p : Nat} : Vec p Rat := fun j => if j.val = 0 then 1 else roundoff

private theorem absorb (l : List (Fin 32)) (hl : ∀ j ∈ l, j.val ≠ 0) (t : Reduction 32)
    (ht : Runs spread spread t 1) :
    Runs spread spread (l.foldl (fun t j => .add t (.term j)) t) 1 := by
  induction l generalizing t with
  | nil => exact ht
  | cons j l ih =>
    refine ih (fun i hi => hl i (List.mem_cons_of_mem _ hi)) _ (.add ht (.term j) ?_)
    rw [spread, ite_eq_right (hl j List.mem_cons_self)]
    decide +kernel

/-- One order of 32 terms loses `31u`, so the linear growth in the budget is necessary. -/
example : ∃ t v, t.Covers ∧ Runs (p := 32) spread spread t v ∧
    total (k := 32) spread - v = 31 * roundoff :=
  ⟨_, 1, by unfold Reduction.Covers; decide +kernel,
    absorb ((List.finRange 32).drop 1) (by decide +kernel) _ (.term 0), by decide +kernel⟩

private def ones : Vec 2 Rat := fun _ => 1
private def both : Reduction 2 := .add (.term 0) (.term 1)

private theorem both_runs {f g : Vec 2 Rat} {v : Rat} (h : nearest64 (g 0 + g 1) v) :
    Runs f g both v := .add (.term 0) (.term 1) h

/-- A complete production run on a single point. -/
private def pointRun : Projection ones spread spread (projectionRadius 2)
    (1 - 48 * roundoff) (1 + 48 * roundoff) where
  a := spread
  b := spread
  lowTree := both
  highTree := both
  sizeTree := both
  low := 1
  high := 1
  size := 1
  shifted := 1
  radius := 48 * roundoff
  left := 1 - 48 * roundoff
  right := 1 + 48 * roundoff
  products := by decide +kernel
  covers := by unfold Reduction.Covers; decide +kernel
  lowSum := both_runs (by decide +kernel)
  highSum := both_runs (by decide +kernel)
  sizeSum := both_runs (by decide +kernel)
  shift := by decide +kernel
  scale := by decide +kernel
  leftEnd := by decide +kernel
  rightEnd := by decide +kernel

/-- The upper sum alone misses the exact product. The published end does not. -/
example : pointRun.high < dot ones spread ∧ dot ones spread ≤ 1 + 48 * roundoff :=
  ⟨by decide +kernel, (projection_values (by decide) (production_radii 2).1 pointRun
    fun _ => ⟨Rat.le_refl, Rat.le_refl⟩).1.2⟩

end Controls

end Spike.Linear
