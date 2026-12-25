import Natural
import Lean.Elab.Command
import RealFit
import StudentTable

/-!
# What a successful printed verdict says about real settings

`verdict` is the pure function whose name `main` prints and whose code it returns. The theorems
start from that pair and end at the strict one-sided inequality, with the Student t quantile
defined by its distribution function, at every real setting within the declared tolerances. The
data, side, limit and tolerances are the ones parsed from the raw snapshot.

The conclusion is an inequality between computed quantities. Nothing here models the responses as
random, so it carries no statement about how often a future run meets the limit.
-/

namespace Spike.Linear.Live

/-- Every factor is within its declared tolerance of its declared setting. -/
def Within (s : Source) (z : Point ℝ) : Prop :=
  |z.a - s.settings.a.value| ≤ s.settings.a.width ∧
  |z.b - s.settings.b.value| ≤ s.settings.b.width ∧
  |z.c - s.settings.c.value| ≤ s.settings.c.width

/-- The declared setting itself. -/
noncomputable def nominal (s : Source) : Point ℝ :=
  ⟨s.settings.a.value, s.settings.b.value, s.settings.c.value⟩

noncomputable def lift (x : Point Rat) : Point ℝ := x.map fun q : Rat => (q : ℝ)

/-- One observation for each run in the snapshot. -/
noncomputable def runs (rows : List Run) : Data := rows.map fun r => (lift r.levels, (r.value : ℝ))

/-- One observation for each batch mean. -/
noncomputable def means (bs : List Batch) : Data := bs.map fun b => (lift b.levels, (b.mean : ℝ))

/-- The fit exists, and one real `q` is the 95th percentile of Student's t on `n - 10` degrees of
freedom and clears the snapshot's limit on its declared side at every real setting in the box. -/
structure Certified (s : Source) (l : Data) : Prop where
  size : 10 < l.length
  rank : IsUnit (normal l).det
  nominal : Within s (nominal s)
  clears : ∃ q : ℝ, 0 < q ∧ (∀ y, Student.cdf (l.length - 10) y = 19 / 20 ↔ y = q) ∧
    ∀ z, Within s z → Clears s.side s.limit l q z

theorem Certified.perm {s : Source} {l k : Data} (h : l.Perm k) (c : Certified s l) :
    Certified s k := by
  obtain ⟨size, rank, mid, q, pos, hq, all⟩ := c
  rw [h.length_eq] at size hq
  exact ⟨size, normal_perm h ▸ rank, mid, q, pos, hq, fun z hz => (all z hz).perm h⟩

private theorem scaled_mem {v w c h : Rat} {x : ℝ} (hh : 0 < h) (hx : |x - v| ≤ w) :
    (((v - w - c) / h : Rat) : ℝ) ≤ (x - c) / h ∧
      (x - c) / h ≤ (((v + w - c) / h : Rat) : ℝ) := by
  have hh : (0 : ℝ) ≤ h := by exact_mod_cast hh.le
  obtain ⟨lo, hi⟩ := abs_le.1 hx
  push_cast
  exact ⟨div_le_div_of_nonneg_right (by linarith) hh, div_le_div_of_nonneg_right (by linarith) hh⟩

private theorem width_nonneg {v w c h : Rat} (hh : 0 < h)
    (hp : (v - w - c) / h ≤ (v + w - c) / h) : |(v : ℝ) - v| ≤ w := by
  have := (div_le_div_iff_of_pos_right hh).1 hp
  rw [sub_self, abs_zero]
  exact_mod_cast (by linarith : 0 ≤ w)

/-- The checker's threshold is the table row for `n - 10`, on the snapshot's side and limit, and
its coded box holds the coded image of every real setting within the tolerances. -/
theorem derive_threshold {s : Source} {d : Derived} (h : derive s = some d) :
    aggregate s.rows = some (List.ofFn d.batches) ∧
    (∃ t, quantile (d.n - 10) = some t ∧ d.study.limit = some ⟨s.side, s.limit, t⟩) ∧
    (∀ z, Within s z → Inside reals.cast d.study.box (encodeReal d.coding z)) ∧
    (Proper d.study.box → Within s (nominal s)) := by
  have pos := (derive_coded h).positive
  simp only [derive, Option.bind_eq_bind, Option.bind_eq_some_iff] at h
  obtain ⟨rows, hrows, t, ht, a, _, b, _, c, _, eq⟩ := h
  cases eq
  refine ⟨by rw [hrows]; exact congrArg some List.ofFn_getElem.symm, ⟨t, ht, rfl⟩, ?_, ?_⟩
  · exact fun z hz => ⟨scaled_mem pos.1 hz.1, scaled_mem pos.2.1 hz.2.1,
      scaled_mem pos.2.2 hz.2.2⟩
  · exact fun hp => ⟨width_nonneg pos.1 hp.1, width_nonneg pos.2.1 hp.2.1,
      width_nonneg pos.2.2 hp.2.2⟩

private theorem coded_rows {s : Source} {d : Derived} (h : derive s = some d) :
    (List.ofFn fun i => (lift (d.study.points i), (d.study.y i : ℝ))) =
      recode d.coding (means (List.ofFn d.batches)) := by
  simp only [recode, means, List.map_ofFn]
  congr 1
  funext i
  obtain ⟨hx, hy⟩ := (derive_sound h).2 i
  simp [hx, hy, lift, Point.map, encode, encodeReal]

private theorem liftV_eq {n : ℕ} (v : Vec n Rat) : liftV reals.cast v = fun i => (v i : ℝ) := rfl

private theorem design_eq {n : ℕ} (pts : Vec n (Point Rat)) :
    liftM reals.cast (design pts) = fun i => features (lift (pts i)) :=
  funext fun _ => cast_features reals _

private theorem sqrt_div {v s : ℝ} {n : ℕ} (hn : 0 < n) (h : v * n = s) : √v = √(s / n) := by
  rw [eq_div_of_mul_eq (Nat.cast_ne_zero.2 hn.ne') h]

theorem certified_of_agreement {raw observed cert : String} {r : Replay} {k : Claim}
    (a : Agreement reals raw observed cert r k) :
    Certified r.input (means (List.ofFn r.data.batches)) := by
  obtain ⟨-, ⟨t, ht, lim⟩, inside, mid⟩ := derive_threshold a.derived
  have coded := coded_rows a.derived
  obtain ⟨proper, ⟨hn, inv, hb, -, var_nonneg, var_eq, -, -⟩, l, hl, lo, -, claim⟩ := a.box
  rw [lim] at hl
  cases hl
  have df : 0 < r.data.n - 10 := Nat.sub_pos_of_lt hn
  have len : (means (List.ofFn r.data.batches)).length = r.data.n := by simp [means]
  rw [design_eq] at inv hb var_eq
  rw [liftV_eq r.data.study.y] at hb var_eq
  obtain ⟨rank, hp, hv⟩ := checked_fit (y := fun i => (r.data.study.y i : ℝ)) inv
  rw [← hb] at hp
  have squares_eq := rss_eq (pts := fun i => lift (r.data.study.points i))
    (y := fun i => (r.data.study.y i : ℝ)) hp
  have lev_nonneg (x : Point ℝ) : 0 ≤ leverage (liftM reals.cast r.proof.model.inv.matrix)
      (features x) := by
    rw [leverage_identity inv]
    exact (squares _).1
  rw [squares_eq, show reals.cast ((r.data.n - 10 : ℕ) : Rat) = ((r.data.n - 10 : ℕ) : ℝ) from
    Rat.cast_natCast _] at var_eq
  have dev : √(reals.cast r.proof.model.variance) = deviation
      (List.ofFn fun i => (lift (r.data.study.points i), (r.data.study.y i : ℝ))) := by
    rw [deviation, List.length_ofFn]
    exact sqrt_div df var_eq
  rw [coded] at rank dev hp hv
  obtain ⟨rank', same, slev⟩ := recode_fit _ _ rank
  rw [deviation_recode _ _ rank] at dev
  obtain ⟨q, ⟨above, below⟩, hq⟩ := Student.quantile_sound ht
  have pos := Student.pos_of_cdf_eq df ((hq q).2 rfl)
  refine ⟨by rwa [len], rank', mid proper, q, pos, by rwa [len], fun z hz => ?_⟩
  exact clears_of_above pos.le var_nonneg (lev_nonneg _) dev ((hp _).trans (same z))
    ((hv _).trans (slev z)) ((claim _ (inside z hz)).2.2 q above.le below.le)

/-- Independent claims, printed as `verified` or `fallback`: every row of the fit is one run. -/
theorem independent_verdict {raw observed cert name : String} {code : UInt32}
    (result : verdict raw observed cert = (name, code)) (ok : code ∈ [0, 4, 5, 6]) :
    (name, code) ∈ [("verified", 0), ("verified (training leverage 1)", 5),
      ("fallback", 4), ("fallback (training leverage 1)", 6)] ∧
    ∃ s, parse source (tokens raw) = some s ∧ (∀ r ∈ s.rows, r.group = none) ∧
      Certified s (runs s.rows) := by
  obtain ⟨r, k, a, printed, -, single, -⟩ := verdict_sound reals raw observed cert name code result
    (by rintro rfl; exact absurd ok (by decide)) (by rintro rfl; exact absurd ok (by decide))
  have allowed := a.allowed
  have cert' (ne : k ≠ .grouped) : Certified r.input (runs r.input.rows) := by
    refine (certified_of_agreement a).perm (((single ne).map _).trans (.of_eq ?_))
    simp [runs, Run.single, Function.comp_def]
  cases k with
  | verified =>
    refine ⟨?_, r.input, a.input, allowed.2, cert' nofun⟩
    rcases printed with ⟨rfl, rfl, -⟩ | ⟨rfl, rfl, -⟩ <;> simp
  | grouped =>
    obtain ⟨-, rfl⟩ := printed
    exact absurd ok (by decide)
  | fallback =>
    refine ⟨?_, r.input, a.input, allowed.2.2.2, cert' nofun⟩
    rcases printed with ⟨rfl, rfl, -⟩ | ⟨rfl, rfl, -⟩ <;> simp

/-- Grouped calculations, printed as `calculation_only grouped`: each row of the fit is a batch
mean, and some run belongs to a declared group. -/
theorem grouped_verdict {raw observed cert name : String}
    (result : verdict raw observed cert = (name, 3)) :
    name = "calculation_only grouped" ∧
    ∃ s batches, parse source (tokens raw) = some s ∧ (∃ r ∈ s.rows, r.group ≠ none) ∧
      aggregate s.rows = some batches ∧ Aggregates batches s.rows ∧
      Certified s (means batches) := by
  obtain ⟨r, k, a, printed, -, -, -⟩ := verdict_sound reals raw observed cert name 3 result
    (by decide) (by decide)
  have allowed := a.allowed
  cases k with
  | grouped =>
    have agg := (derive_threshold a.derived).1
    exact ⟨printed.1, r.input, _, a.input, allowed.2, agg, aggregate_sound agg,
      certified_of_agreement a⟩
  | verified => rcases printed with ⟨-, h, -⟩ | ⟨-, h, -⟩ <;> exact absurd h (by decide)
  | fallback => rcases printed with ⟨-, h, -⟩ | ⟨-, h, -⟩ <;> exact absurd h (by decide)

end Spike.Linear.Live

open Lean Spike.Linear.Live in
run_elab do
  for decl in [``predict_least, ``recode_fit, ``checked_fit, ``clears_of_above, ``derive_threshold,
      ``certified_of_agreement, ``independent_verdict, ``grouped_verdict] do
    for ax in ← collectAxioms decl do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "Unexpected dependency {ax}"
