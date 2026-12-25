import Fit

/-! The one-run width floor of `docs/contracts/study-effects.md`: `h ≥ 1/n` with an intercept,
so a range no wider than `2 t s √(1 + 1/n)` strictly contains no one-run prediction interval. -/

open Lean.Grind Std
namespace Spike.Linear

variable {n p : Nat} {R : Type} [CommRing R]

def ones : Vec n R := fun _ => 1
def flat (c : R) : Vec n R := fun i => ones i * c

/-- Column `j` of the design is the intercept. -/
def Intercept (X : Mat n p R) (j : Fin p) : Prop := ∀ i, X i j = 1

/-- The prediction at `q` is `dot (weights X B q) y`. -/
def weights (X : Mat n p R) (B : Mat p p R) (q : Vec p R) : Vec n R := mv X (mv B q)

/-- The mean design row, when `c = 1/n`. -/
def centroid (X : Mat n p R) (c : R) : Vec p R := mv (tr X) (flat c)

theorem dot_flat (x : Vec n R) (c : R) : dot x (flat c) = dot x ones * c := dot_scale x ones c

theorem flat_square {c : R} (hc : dot (ones : Vec n R) ones * c = 1) :
    dot (flat c : Vec n R) (flat c) = c := by
  rw [dot_flat, dot_comm, dot_flat, hc, Semiring.one_mul]

theorem weights_action {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B)
    (q : Vec p R) : mv (tr X) (weights X B q) = q := by
  rw [weights, ← gram_action, inv]

theorem weights_predict {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B)
    (q : Vec p R) (y : Vec n R) : dot (weights X B q) y = dot q (beta X B y) := by
  rw [weights, dot_comm, adjoint, ← inv (mv (tr X) y), gram_swap, inv, dot_comm]
  rfl

theorem weights_sum {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) {j : Fin p}
    (hX : Intercept X j) (q : Vec p R) : dot (weights X B q) ones = q j := by
  have h := congrFun (weights_action inv q) j
  have hc : tr X j = ones := funext hX
  rw [← h, dot_comm]
  change _ = dot (tr X j) _
  rw [hc]

/-- The excess over `c = 1/n` is the squared distance of the weights from equal weights. -/
theorem floor_identity {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) {j : Fin p}
    (hX : Intercept X j) {q : Vec p R} (hq : q j = 1) {c : R}
    (hc : dot (ones : Vec n R) ones * c = 1) :
    leverage B q = c + dot (diff (weights X B q) (flat c)) (diff (weights X B q) (flat c)) := by
  have hs := weights_sum inv hX q
  have hl : leverage B q = dot (weights X B q) (weights X B q) := leverage_identity inv q
  have hw : dot (weights X B q) (flat c) = c := by
    rw [dot_flat, hs, hq, Semiring.one_mul]
  rw [dot_diff, dot_comm (weights X B q) (diff _ _), dot_comm (flat c) (diff _ _),
    dot_diff, dot_diff, dot_comm (flat c) (weights X B q), hw, flat_square hc, hl]
  grind

theorem centroid_intercept {X : Mat n p R} {j : Fin p} (hX : Intercept X j) {c : R}
    (hc : dot (ones : Vec n R) ones * c = 1) : centroid X c j = 1 := by
  change dot (tr X j) (flat c) = 1
  rw [show tr X j = ones from funext hX, dot_flat, hc]

/-- Every full-rank intercept design attains the floor at its mean row. -/
theorem centroid_leverage {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) {j : Fin p}
    (hX : Intercept X j) {c : R} (hc : dot (ones : Vec n R) ones * c = 1) :
    leverage B (centroid X c) = c := by
  rw [leverage, centroid, ← adjoint, dot_comm]
  change dot (weights X B (centroid X c)) (flat c) = c
  rw [dot_flat, weights_sum inv hX, centroid_intercept hX hc, Semiring.one_mul]

theorem ones_count : dot (ones : Vec n Rat) ones = n := by
  induction n with
  | zero => rfl
  | succ n ih =>
    simp only [dot, total, ones] at *
    rw [ih]
    grind

/-- The squared form of `2 t √(v (1 + c)) < hi - lo`. -/
def Roomy (lo hi t v c : R) [LT R] : Prop :=
  lo < hi ∧ 4*(t*t*(v*(1+c))) < (hi-lo)*(hi-lo)

/-- Rule out a range for one new run from the run count, critical value and residual variance. -/
def tooNarrow (n : Nat) (lo hi t v : Rat) : Bool :=
  decide (0 < n ∧ 0 ≤ t ∧ 0 ≤ v ∧
    (hi ≤ lo ∨ (hi-lo)*(hi-lo) ≤ 4*(t*t*(v*(1+1/(n : Rat))))))

variable [LE R] [LT R] (e : Embedding R)

theorem ones_inverse (hn : 0 < n) :
    dot (ones : Vec n R) ones * e.cast (1/(n : Rat)) = 1 := by
  have h : (ones : Vec n R) = liftV e.cast ones := funext fun _ => e.one.symm
  have hr : (n : Rat) ≠ 0 := Rat.ne_of_gt (Rat.natCast_pos.mpr hn)
  rw [h, ← cast_dot, ← e.mul, ones_count, Rat.div_def, Rat.one_mul, Rat.mul_inv_cancel _ hr, e.one]

variable [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

theorem inverse_nonneg (hn : 0 < n) : (0:R) ≤ e.cast (1/(n : Rat)) := by
  rw [← flat_square (ones_inverse e hn)]
  exact (squares _).1

theorem leverage_floor {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) {j : Fin p}
    (hX : Intercept X j) {q : Vec p R} (hq : q j = 1) (hn : 0 < n) :
    e.cast (1/(n : Rat)) ≤ leverage B q := by
  have h := floor_identity inv hX hq (ones_inverse e hn)
  have := (squares (diff (weights X B q) (flat (e.cast (1/(n : Rat)))))).1
  grind

/-- The mean design row is the only setting on the floor. -/
theorem floor_eq_iff {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) {j : Fin p}
    (hX : Intercept X j) {q : Vec p R} (hq : q j = 1) (hn : 0 < n) :
    leverage B q = e.cast (1/(n : Rat)) ↔ q = centroid X (e.cast (1/(n : Rat))) := by
  constructor
  · intro h
    have hi := floor_identity inv hX hq (ones_inverse e hn)
    have hz := (squares (diff (weights X B q) (flat (e.cast (1/(n : Rat)))))).2 (by grind)
    have hw : weights X B q = flat (e.cast (1/(n : Rat))) := by
      funext i
      have := congrFun hz i
      simp only [diff] at this
      grind
    rw [centroid, ← hw, weights_action inv]
  · rintro rfl
    exact centroid_leverage inv hX (ones_inverse e hn)

private theorem scaled_le {t T v V c h : R} (ht : 0 ≤ t) (hT : t ≤ T) (hv : 0 ≤ v) (hV : v ≤ V)
    (hc : 0 ≤ 1+c) (hh : c ≤ h) : t*t*(v*(1+c)) ≤ T*T*(V*(1+h)) := by
  have hT0 := le_trans ht hT
  have hV0 := le_trans hv hV
  have tt : t*t ≤ T*T := le_trans (OrderedRing.mul_le_mul_of_nonneg_left hT ht)
    (OrderedRing.mul_le_mul_of_nonneg_right hT hT0)
  have vv : v*(1+c) ≤ V*(1+h) := le_trans (OrderedRing.mul_le_mul_of_nonneg_right hV hc)
    (OrderedRing.mul_le_mul_of_nonneg_left (by grind) hV0)
  exact le_trans (OrderedRing.mul_le_mul_of_nonneg_right tt (OrderedRing.mul_nonneg hv hc))
    (OrderedRing.mul_le_mul_of_nonneg_left vv (OrderedRing.mul_nonneg hT0 hT0))

private theorem two_margins {a b k : R} (ha : 0 < a) (hb : 0 < b) (ka : k < a*a) (kb : k < b*b) :
    4*k < (a+b)*(a+b) := by
  rcases IsLinearOrder.le_total a b with h | h
  · have := OrderedRing.mul_le_mul_of_nonneg_left h (le_of_lt ha)
    grind
  · have := OrderedRing.mul_le_mul_of_nonneg_left h (le_of_lt hb)
    grind

/-- Two passing one-run margins force the range to exceed the floor width. -/
theorem roomy_of_above {lo hi t T v V c h y : R} (ht : 0 ≤ t) (hT : t ≤ T) (hv : 0 ≤ v)
    (hV : v ≤ V) (hc : 0 ≤ 1+c) (hh : c ≤ h) (up : Above (margin .upper hi y) T (V*factor .prediction h))
    (down : Above (margin .lower lo y) T (V*factor .prediction h)) : Roomy lo hi t v c := by
  simp only [Above, margin, factor] at up down
  have hk := scaled_le ht hT hv hV hc hh
  have := two_margins up.1 down.1 up.2 down.2
  have he : (hi-y)+(y-lo) = hi-lo := by grind
  rw [he] at this
  exact ⟨by grind, by grind⟩

omit [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R] in
private theorem cast_four : e.cast 4 = 4 := by
  rw [show (4:Rat) = 1+1+1+1 by decide +kernel]
  simp only [e.add, e.one]
  grind

/-- Soundness for every real setting, critical value and variance at or above the checked ones. -/
theorem tooNarrow_sound {lo hi t v : Rat} (ok : tooNarrow n lo hi t v)
    {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) {j : Fin p} (hX : Intercept X j)
    {q : Vec p R} (hq : q j = 1) {T V : R} (hT : e.cast t ≤ T) (hV : e.cast v ≤ V) (y : R) :
    ¬(Above (margin .upper (e.cast hi) y) T (V*factor .prediction (leverage B q)) ∧
      Above (margin .lower (e.cast lo) y) T (V*factor .prediction (leverage B q))) := by
  simp only [tooNarrow, decide_eq_true_eq] at ok
  obtain ⟨hn, ht, hv, narrow⟩ := ok
  rintro ⟨up, down⟩
  have ht := e.le ht
  have hv := e.le hv
  rw [e.zero] at ht hv
  have hc := inverse_nonneg e hn
  have one : (0:R) < 1 := OrderedRing.zero_lt_one
  have room := roomy_of_above ht hT hv hV (by grind) (leverage_floor e inv hX hq hn) up down
  rcases narrow with h | h
  · exact not_le.mpr room.1 (e.le h)
  · have h := e.le h
    simp only [e.mul, e.sub, e.add, e.one, cast_four] at h
    exact not_le.mpr room.2 h

/-- The same statement for the interval `y ± T r`, where `r = √(V (1 + h))`. -/
theorem tooNarrow_interval {lo hi t v : Rat} (ok : tooNarrow n lo hi t v)
    {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) {j : Fin p} (hX : Intercept X j)
    {q : Vec p R} (hq : q j = 1) {T V r : R} (hT : e.cast t ≤ T) (hV : e.cast v ≤ V)
    (hr : 0 ≤ r) (square : r*r = V*(1+leverage B q)) (y : R) :
    ¬(e.cast lo < y - T*r ∧ y + T*r < e.cast hi) := by
  have ht : 0 ≤ T := by
    simp only [tooNarrow, decide_eq_true_eq] at ok
    have := e.le ok.2.1
    rw [e.zero] at this
    exact le_trans this hT
  intro h
  exact tooNarrow_sound e ok inv hX hq hT hV y
    ⟨(above_iff _ T _ r ht hr square).mpr (by simp only [margin]; grind),
      (above_iff _ T _ r ht hr square).mpr (by simp only [margin]; grind)⟩

omit [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R] in
/-- Shifting every response moves a prediction to any value without changing the residual. -/
theorem recenter {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B) {j : Fin p}
    {q : Vec p R} (hq : q j = 1) (y : Vec n R) (m : R) :
    ∃ z, rss X z (beta X B z) = rss X y (beta X B y) ∧ dot q (beta X B z) = m := by
  let u : Vec p R := fun i => unit j i * (dot q (beta X B y) - m)
  have hu : dot q u = dot q (beta X B y) - m := by
    rw [dot_scale, dot_comm, dot_unit, hq, Semiring.one_mul]
  refine ⟨_, (translated inv y u).2, ?_⟩
  rw [(translated inv y u).1, dot_comm, dot_diff, dot_comm _ q, dot_comm u, hu]
  grind

omit [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R] in
private theorem halves : e.cast (1/2) + e.cast (1/2) = 1 := by
  rw [← e.add, show (1/2 + 1/2 : Rat) = 1 by decide +kernel, e.one]

/-- Any range the check lets through is met by some data with the same residual, for every design. -/
theorem tooNarrow_sharp {lo hi t v : Rat} (hn : 0 < n) (ht : 0 ≤ t) (hv : 0 ≤ v)
    (ok : tooNarrow n lo hi t v = false) {X : Mat n p R} {B : Mat p p R}
    (inv : RightInverse X B) {j : Fin p} (hX : Intercept X j) (y : Vec n R) :
    ∃ q z, q j = 1 ∧ rss X z (beta X B z) = rss X y (beta X B y) ∧
      Above (margin .upper (e.cast hi) (dot q (beta X B z))) (e.cast t)
        (e.cast v*factor .prediction (leverage B q)) ∧
      Above (margin .lower (e.cast lo) (dot q (beta X B z))) (e.cast t)
        (e.cast v*factor .prediction (leverage B q)) := by
  simp only [tooNarrow, decide_eq_false_iff_not, _root_.not_and, _root_.not_or, Rat.not_le] at ok
  obtain ⟨wide, room⟩ := ok hn ht hv
  have wide := e.lt wide
  have room := e.lt room
  simp only [e.mul, e.sub, e.add, e.one, cast_four] at room
  have hc := ones_inverse e hn
  have hq := centroid_intercept hX hc
  obtain ⟨z, hz, hm⟩ := recenter inv hq y (e.cast (1/2)*(e.cast lo+e.cast hi))
  refine ⟨_, z, hq, hz, ?_⟩
  have half := halves e
  generalize e.cast (1/2) = d at *
  rw [centroid_leverage inv hX hc, hm]
  simp only [Above, margin, factor]
  have hu : e.cast hi - d*(e.cast lo+e.cast hi) = d*(e.cast hi-e.cast lo) := by grind
  have hl : d*(e.cast lo+e.cast hi) - e.cast lo = d*(e.cast hi-e.cast lo) := by grind
  rw [hu, hl]
  generalize ha : d*(e.cast hi-e.cast lo) = a
  have twice : e.cast hi-e.cast lo = a+a := by grind
  rw [twice] at room
  exact ⟨⟨by grind, by grind⟩, ⟨by grind, by grind⟩⟩

omit [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R] in
/-- At equality both ends of the interval touch the range, so the strict verdict still fails. -/
theorem contact {lo hi t v r : R} {X : Mat n p R} {B : Mat p p R} (inv : RightInverse X B)
    {j : Fin p} (hX : Intercept X j) (hn : 0 < n) (y : Vec n R)
    (square : r*r = v*(1+e.cast (1/(n : Rat)))) (width : hi-lo = 2*(t*r)) :
    ∃ q z, q j = 1 ∧ rss X z (beta X B z) = rss X y (beta X B y) ∧
      r*r = v*factor .prediction (leverage B q) ∧
      dot q (beta X B z) - t*r = lo ∧ dot q (beta X B z) + t*r = hi := by
  have hc := ones_inverse e hn
  have hq := centroid_intercept hX hc
  obtain ⟨z, hz, hm⟩ := recenter inv hq y (lo + t*r)
  refine ⟨_, z, hq, hz, ?_, ?_, ?_⟩
  · rw [centroid_leverage inv hX hc]
    exact square
  · rw [hm]; grind
  · rw [hm]; grind

omit [LawfulOrderLT R] [OrderedRing R] in
private theorem above_low {y v : R} {l : Threshold} {out : Verdict}
    (h : DecisionResult e y v out (some l)) :
    Above (margin l.side (e.cast l.value) y) (e.cast l.t.lo) v := by
  obtain ⟨_, le, h⟩ := h
  cases out with
  | accept => exact h _ (le_refl _) le
  | unresolved => exact h.1
  | reject => exact h.elim

private theorem fit_above {X : Mat n p Rat} {y : Vec n Rat} {q : Vec p Rat} {l : Threshold}
    {c : Claim p} (ok : fit X y .prediction q (some l) c ≠ .reject) :
    RightInverse X c.inv.matrix ∧ Above (margin l.side l.value c.value) l.t.lo
      (c.variance*factor .prediction (leverage c.inv.matrix q)) := by
  obtain ⟨_, _, _, inv, _, _, _, _, _, hh, _, _, h⟩ :=
    fit_sound rationals X y .prediction q (some l) c ok
  refine ⟨inv, ?_⟩
  have h := above_low rationals h
  rw [hh] at h
  exact h

/-- The fit checker rejects a side of every range that `tooNarrow` rules out. -/
theorem fit_rejects_narrow {X : Mat n p Rat} {y : Vec n Rat} {q : Vec p Rat} {j : Fin p}
    (hX : Intercept X j) (hq : q j = 1) {lo hi : Rat} {t : Interval} {c : Claim p}
    (ok : tooNarrow n lo hi t.lo c.variance) :
    fit X y .prediction q (some ⟨.upper, hi, t⟩) c = .reject ∨
    fit X y .prediction q (some ⟨.lower, lo, t⟩) c = .reject := by
  apply Classical.byContradiction
  intro h
  rw [_root_.not_or] at h
  obtain ⟨inv, up⟩ := fit_above h.1
  exact tooNarrow_sound rationals ok inv hX hq Rat.le_refl Rat.le_refl _ ⟨up, (fit_above h.2).2⟩

private theorem fit_accept {X : Mat n p Rat} {y : Vec n Rat} {q : Vec p Rat} {l : Threshold}
    {c : Claim p} (ok : fit X y .prediction q (some l) c = .accept) :
    Above (margin l.side l.value c.value) l.t.hi
      (c.variance*factor .prediction (leverage c.inv.matrix q)) := by
  have h := fit_sound rationals X y .prediction q (some l) c (by rw [ok]; decide)
  rw [ok] at h
  obtain ⟨_, _, _, _, _, _, _, _, _, hh, _, _, _, le, h⟩ := h
  rw [hh] at h
  exact h _ le Rat.le_refl

/-- At the upper critical value the check rules out accepting both sides. -/
theorem fit_not_accepted {X : Mat n p Rat} {y : Vec n Rat} {q : Vec p Rat} {j : Fin p}
    (hX : Intercept X j) (hq : q j = 1) {lo hi : Rat} {t : Interval} {c : Claim p}
    (ok : tooNarrow n lo hi t.hi c.variance) :
    ¬(fit X y .prediction q (some ⟨.upper, hi, t⟩) c = .accept ∧
      fit X y .prediction q (some ⟨.lower, lo, t⟩) c = .accept) := fun ⟨up, down⟩ =>
  tooNarrow_sound rationals ok (fit_above (by rw [up]; decide)).1 hX hq Rat.le_refl Rat.le_refl _
    ⟨fit_accept up, fit_accept down⟩

end Spike.Linear
