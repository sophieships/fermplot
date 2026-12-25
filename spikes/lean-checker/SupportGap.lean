import BoxVerify

open Std Lean.Grind
namespace Spike.Linear

variable {n : Nat} {R : Type} [CommRing R]

private abbrev square (i : Fin 6) : Fin 10 := i.natAdd 4

private def pair (B : Mat 10 10 R) (i j : Fin 10) : R := B i j + B j i

private def quartic (B : Mat 10 10 R) : Mat 6 6 R := fun i j => B (square i) (square j)

private theorem blocks (B : Mat 10 10 R) (v : Vec 10 R) :
    let u := fun j => v (square j)
    let c := fun i => dot (fun j => pair B i (square j)) u
    leverage B v =
      v 0 * (B 0 0 * v 0 + pair B 0 1 * v 1 + pair B 0 2 * v 2 + pair B 0 3 * v 3 + c 0) +
      v 1 * (B 1 1 * v 1 + pair B 1 2 * v 2 + pair B 1 3 * v 3 + c 1) +
      v 2 * (B 2 2 * v 2 + pair B 2 3 * v 3 + c 2) +
      v 3 * (B 3 3 * v 3 + c 3) + leverage (quartic B) u := by
  simp [leverage, mv, dot, total, pair, quartic]
  grind (ringSteps := 1000000)

/-- The terms of `H - leverage B (features x)` with degree at most two. -/
def gapPoly (B : Mat 10 10 Rat) (H : Rat) : Poly :=
  let p := pair B
  ⟨H - B 0 0, 0 - p 0 1, 0 - p 0 2, 0 - p 0 3,
    0 - (p 0 4 + p 1 2), 0 - (p 0 5 + p 1 3), 0 - (p 0 6 + p 2 3),
    0 - (p 0 7 + B 1 1), 0 - (p 0 8 + B 2 2), 0 - (p 0 9 + B 3 3)⟩

private def reach (w : Box) : Rat :=
  let r := fun i : Interval => max i.lo.abs i.hi.abs
  max (r w.a) (max (r w.b) (r w.c))

private def weight (B : Mat 10 10 Rat) : Rat :=
  total fun i => total fun j => (quartic B i j).abs

-- Diagonal dominance handles each mixed term. The box size limits the quartic terms.
def gapBound (B : Mat 10 10 Rat) (H : Rat) (w : Box) (k : Rat) : Bool :=
  let p := gapPoly B H
  let need := 2 * (k + reach w * reach w * weight B)
  decide (0 ≤ p.k ∧ (p.a = 0 ∧ p.b = 0 ∧ p.c = 0) ∧
    (∀ i ∈ [1,2,3], ∀ j, pair B i (square j) = 0) ∧
    need + p.ab.abs + p.ac.abs ≤ 2 * p.aa ∧
    need + p.ab.abs + p.bc.abs ≤ 2 * p.bb ∧
    need + p.ac.abs + p.bc.abs ≤ 2 * p.cc)

def gapCheck (s : Study n) (m : Model) (k : Rat) : Bool :=
  decide (Proper s.box ∧ 0 ≤ k) && checked s m && spans s && gapBound m.inv.matrix m.H s.box k

def gapProof : Read (Model × Rat) := do
  let m ← readModel
  guard ((← word) = "gap")
  return (m, ← rat)

def verifyGap (raw cert : String) : Bool :=
  match submitted gapProof raw cert with
  | some (r, m, k) => gapCheck r.study m k
  | none => false

def normSq (x : Point R) : R := x.a*x.a + x.b*x.b + x.c*x.c

variable [LE R] [LT R] (e : Embedding R)

private theorem expand (B : Mat 10 10 Rat) (H : Rat) (x : Point R)
    (cubic : ∀ i ∈ [1,2,3], ∀ j, pair B i (square j) = 0) :
    e.cast H - leverage (liftM e.cast B) (features x) =
      score (gapPoly B H) e.cast x -
        leverage (quartic (liftM e.cast B)) (fun j => features x (square j)) := by
  have none (i) (hi : i ∈ [1,2,3]) :
      dot (fun j => pair (liftM e.cast B) i (square j)) (fun j => features x (square j)) = 0 := by
    have h : (fun j => pair (liftM e.cast B) i (square j)) = fun _ => 0 := by
      funext j
      simpa only [pair, liftM, liftV, e.add, e.zero] using congrArg e.cast (cubic i hi j)
    rw [h, dot_zero]
  have h := blocks (liftM e.cast B) (features x)
  simp only [none 1 (by simp), none 2 (by simp), none 3 (by simp)] at h
  have constant : features x 0 = 1 := rfl
  have a : features x 1 = x.a := rfl
  have b : features x 2 = x.b := rfl
  have c : features x 3 = x.c := rfl
  have squares : dot (fun j => pair (liftM e.cast B) 0 (square j)) (fun j => features x (square j)) =
      pair (liftM e.cast B) 0 4 * (x.a*x.b) + (pair (liftM e.cast B) 0 5 * (x.a*x.c) +
      (pair (liftM e.cast B) 0 6 * (x.b*x.c) + (pair (liftM e.cast B) 0 7 * (x.a*x.a) +
      (pair (liftM e.cast B) 0 8 * (x.b*x.b) + (pair (liftM e.cast B) 0 9 * (x.c*x.c) + 0))))) := rfl
  rw [constant, a, b, c, squares] at h
  rw [h]
  simp only [score, mixed, gapPoly, pair, e.sub, e.add, e.zero, liftM, liftV]
  grind

private def Within (s v : R) : Prop := 0 - s ≤ v ∧ v ≤ s

variable [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

private theorem Within.mul {s t u v : R} (hu : Within s u) (hv : Within t v) :
    Within (s*t) (u*v) := by
  unfold Within at *
  have a := OrderedRing.mul_nonneg (show 0 ≤ s - u by grind) (show 0 ≤ t + v by grind)
  have b := OrderedRing.mul_nonneg (show 0 ≤ s + u by grind) (show 0 ≤ t - v by grind)
  have c := OrderedRing.mul_nonneg (show 0 ≤ s - u by grind) (show 0 ≤ t - v by grind)
  have d := OrderedRing.mul_nonneg (show 0 ≤ s + u by grind) (show 0 ≤ t + v by grind)
  grind

omit [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R] in
private theorem within_abs (q : Rat) : Within (e.cast q.abs) (e.cast q) := by
  have lo := e.le (show 0 - q.abs ≤ q by unfold Rat.abs; grind)
  have hi := e.le (show q ≤ q.abs by unfold Rat.abs; grind)
  rw [e.sub, e.zero] at lo
  exact ⟨lo, hi⟩

private theorem within_total (f : Vec n R) (a : Vec n Rat) (s : R)
    (h : ∀ i, Within (e.cast (a i) * s) (f i)) : Within (e.cast (total a) * s) (total f) := by
  induction n with
  | zero => simp only [Within, total, e.zero]; grind
  | succ n ih =>
    have := h 0
    have := ih (fun i => f i.succ) (fun i => a i.succ) (fun i => h i.succ)
    simp only [Within, total, e.add] at *
    grind

private theorem within_reach (w : Box) (x : Point R) (hx : Inside e.cast w x) :
    Within (e.cast (reach w)) x.a ∧ Within (e.cast (reach w)) x.b ∧ Within (e.cast (reach w)) x.c := by
  have side (i : Interval) (t : R) (hi : max i.lo.abs i.hi.abs ≤ reach w)
      (ht : e.cast i.lo ≤ t ∧ t ≤ e.cast i.hi) : Within (e.cast (reach w)) t := by
    have lo := within_abs e i.lo
    have hi' := within_abs e i.hi
    have := e.le (Std.max_le_iff.mp hi).1
    have := e.le (Std.max_le_iff.mp hi).2
    unfold Within at *
    grind
  have outer := Std.max_le_iff.mp (show reach w ≤ reach w from le_refl _)
  have inner := Std.max_le_iff.mp outer.2
  exact ⟨side w.a _ outer.1 hx.1, side w.b _ inner.1 hx.2.1, side w.c _ inner.2 hx.2.2⟩

private theorem square_nonneg (t : R) : 0 ≤ t*t := by
  rcases IsLinearOrder.le_total 0 t with h | h
  · exact OrderedRing.mul_nonneg h h
  · exact OrderedRing.mul_nonneg_of_nonpos_of_nonpos h h

private theorem within_squares (s : R) (x : Point R)
    (h : Within s x.a ∧ Within s x.b ∧ Within s x.c) (i : Fin 6) :
    Within (s*s) (features x (square i)) ∧ Within (normSq x) (features x (square i)) := by
  have near : Within (normSq x) (x.a*x.b) ∧ Within (normSq x) (x.a*x.c) ∧ Within (normSq x) (x.b*x.c) ∧
      Within (normSq x) (x.a*x.a) ∧ Within (normSq x) (x.b*x.b) ∧ Within (normSq x) (x.c*x.c) := by
    have := square_nonneg x.a
    have := square_nonneg x.b
    have := square_nonneg x.c
    have mixed (u v : R) := And.intro (square_nonneg (u+v)) (square_nonneg (u-v))
    have := mixed x.a x.b
    have := mixed x.a x.c
    have := mixed x.b x.c
    clear mixed
    unfold Within normSq
    grind
  match i with
  | ⟨0,_⟩ => exact ⟨h.1.mul h.2.1, near.1⟩
  | ⟨1,_⟩ => exact ⟨h.1.mul h.2.2, near.2.1⟩
  | ⟨2,_⟩ => exact ⟨h.2.1.mul h.2.2, near.2.2.1⟩
  | ⟨3,_⟩ => exact ⟨h.1.mul h.1, near.2.2.2.1⟩
  | ⟨4,_⟩ => exact ⟨h.2.1.mul h.2.1, near.2.2.2.2.1⟩
  | ⟨5,_⟩ => exact ⟨h.2.2.mul h.2.2, near.2.2.2.2.2⟩
  | ⟨_+6,h⟩ => contradiction

private theorem quartic_bound (B : Mat 10 10 Rat) (w : Box) (x : Point R) (hx : Inside e.cast w x) :
    leverage (quartic (liftM e.cast B)) (fun j => features x (square j)) ≤
      e.cast (reach w * reach w * weight B) * normSq x := by
  have h := within_squares _ x (within_reach e w x hx)
  have rows (i) : Within (e.cast (total fun j => (quartic B i j).abs) * normSq x)
      (mv (quartic (liftM e.cast B)) (fun j => features x (square j)) i) :=
    within_total e _ _ _ fun j => (within_abs e _).mul (h j).2
  have all := within_total e _ (fun i => total fun j => (quartic B i j).abs)
    (e.cast (reach w) * e.cast (reach w) * normSq x) (fun i => by
      have := (h i).1.mul (rows i)
      rwa [show ∀ a b c : R, a*(b*c) = b*(a*c) by intros; grind] at this)
  have := all.2
  simp only [e.mul, weight]
  unfold leverage dot
  grind

private theorem mixed_bound (q : Rat) (u v : R) :
    0 ≤ e.cast q.abs * (u*u + v*v) + 2 * (e.cast q * u * v) := by
  have h := within_abs e q
  unfold Within at h
  have a := OrderedRing.mul_nonneg (show 0 ≤ e.cast q.abs + e.cast q by grind) (square_nonneg (u+v))
  have b := OrderedRing.mul_nonneg (show 0 ≤ e.cast q.abs - e.cast q by grind) (square_nonneg (u-v))
  grind

theorem gapBound_sound (B : Mat 10 10 Rat) (H : Rat) (w : Box) (k : Rat) (ok : gapBound B H w k)
    (x : Point R) (hx : Inside e.cast w x) :
    e.cast k * normSq x ≤ e.cast H - leverage (liftM e.cast B) (features x) := by
  simp only [gapBound, decide_eq_true_eq] at ok
  obtain ⟨constant, ⟨a, b, c⟩, cubic, aa, bb, cc⟩ := ok
  rw [expand e B H x cubic]
  have quarticOk := quartic_bound e B w x hx
  generalize gapPoly B H = p at *
  generalize reach w * reach w * weight B = z at *
  have constant := e.le constant
  have aa := OrderedRing.mul_le_mul_of_nonneg_right (e.le aa) (square_nonneg x.a)
  have bb := OrderedRing.mul_le_mul_of_nonneg_right (e.le bb) (square_nonneg x.b)
  have cc := OrderedRing.mul_le_mul_of_nonneg_right (e.le cc) (square_nonneg x.c)
  have ab := mixed_bound e p.ab x.a x.b
  have ac := mixed_bound e p.ac x.a x.c
  have bc := mixed_bound e p.bc x.b x.c
  simp only [e.add, e.mul, cast_nat e] at aa bb cc
  rw [e.zero] at constant
  simp only [score, mixed, a, b, c, e.zero]
  unfold normSq at *
  grind

def GapResult (s : Study n) (m : Model) (k : Rat) : Prop :=
  Proper s.box ∧ 0 ≤ k ∧ FitBox e s m ∧ ∀ x, Inside e.cast s.box x →
    InRanges e s x ∧ Supported e m x ∧
    e.cast k * normSq x ≤ e.cast m.H - leverage (liftM e.cast m.inv.matrix) (features x)

theorem gap_sound (s : Study n) (m : Model) (k : Rat) (ok : gapCheck s m k) : GapResult e s m k := by
  simp only [gapCheck, Bool.and_eq_true, decide_eq_true_eq] at ok
  obtain ⟨⟨⟨⟨box, low⟩, fit⟩, ranges⟩, bound⟩ := ok
  refine ⟨box, low, checked_sound e s m fit, fun x hx => ?_⟩
  have gap := gapBound_sound e _ _ _ _ bound x hx
  have low := e.le low
  rw [e.zero] at low
  have := OrderedRing.mul_nonneg low (square_nonneg x.a)
  have := OrderedRing.mul_nonneg low (square_nonneg x.b)
  have := OrderedRing.mul_nonneg low (square_nonneg x.c)
  refine ⟨spans_sound e s ranges x hx, ?_, gap⟩
  unfold Supported
  unfold normSq at gap
  grind

theorem verifyGap_sound (raw cert : String) (ok : verifyGap raw cert) :
    ∃ r m k tail, tokens cert = tokens raw ++ tail ∧ parse boxRequest (tokens raw) = some r ∧
      parse gapProof tail = some (m, k) ∧ GapResult e r.study m k := by
  simp only [verifyGap] at ok
  split at ok
  · rename_i r m k h
    obtain ⟨tail, echo, hr, hc⟩ := submitted_echo h
    exact ⟨r, m, k, tail, echo, hr, hc, gap_sound e _ _ _ ok⟩
  · contradiction

end Spike.Linear
