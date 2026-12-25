import Verdict

/-! A live claim, read in the units of the factors.

The checker decides a box in coded coordinates. These results carry the decision back to
`Source.window`, the closed box `value ± width` of the source. They use the coding rule only
through `Coded`: another rule needs a new proof of `derive_coded` and nothing else. -/

open Std Lean.Grind
namespace Spike.Linear.Live

/-- Every half-range is positive. -/
def Positive (coding : Box) : Prop := 0 < coding.a.hi ∧ 0 < coding.b.hi ∧ 0 < coding.c.hi

def Source.window (s : Source) : Box := s.settings.map fun t => ⟨t.value - t.width, t.value + t.width⟩

/-- The box with corners `encode coding` of the corners of `w`. -/
def codeBox (coding w : Box) : Box :=
  let lo := encode coding (w.map Interval.lo)
  let hi := encode coding (w.map Interval.hi)
  ⟨⟨lo.a,hi.a⟩, ⟨lo.b,hi.b⟩, ⟨lo.c,hi.c⟩⟩

section Coordinates
variable {R : Type} [CommRing R] [LE R] [LT R] (e : Embedding R)

def toCoded (i : Interval) (x : R) : R := e.cast i.hi⁻¹ * (x - e.cast i.lo)
def toNatural (i : Interval) (z : R) : R := e.cast i.lo + e.cast i.hi * z

/-- `encode` for points of `R`, which has no division. -/
def coordinates (coding : Box) (x : Point R) : Point R :=
  ⟨toCoded e coding.a x.a, toCoded e coding.b x.b, toCoded e coding.c x.c⟩

def natural (coding : Box) (z : Point R) : Point R :=
  ⟨toNatural e coding.a z.a, toNatural e coding.b z.b, toNatural e coding.c z.c⟩

private theorem unit {i : Interval} (pos : 0 < i.hi) : e.cast i.hi * e.cast i.hi⁻¹ = 1 := by
  rw [← e.mul, Rat.mul_inv_cancel _ (by grind), e.one]

theorem toCoded_cast (i : Interval) (v : Rat) :
    toCoded e i (e.cast v) = e.cast ((v - i.lo) / i.hi) := by
  rw [Rat.div_def, e.mul, e.sub, toCoded, CommRing.mul_comm]

theorem coordinates_cast (coding : Box) (w : Point Rat) :
    coordinates e coding (w.map e.cast) = (encode coding w).map e.cast := by
  simp only [coordinates, encode, Point.map, toCoded_cast]

theorem coordinates_natural {coding : Box} (pos : Positive coding) (z : Point R) :
    coordinates e coding (natural e coding z) = z := by
  have axis {i : Interval} (h : 0 < i.hi) (v : R) : toCoded e i (toNatural e i v) = v := by
    have := unit e h
    unfold toCoded toNatural
    grind
  simp only [coordinates, natural, axis pos.1, axis pos.2.1, axis pos.2.2]

theorem natural_coordinates {coding : Box} (pos : Positive coding) (x : Point R) :
    natural e coding (coordinates e coding x) = x := by
  have axis {i : Interval} (h : 0 < i.hi) (v : R) : toNatural e i (toCoded e i v) = v := by
    have := unit e h
    unfold toCoded toNatural
    grind
  simp only [coordinates, natural, axis pos.1, axis pos.2.1, axis pos.2.2]

variable [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

/-- A positive half-range keeps the order, in both directions. -/
theorem toCoded_le {i : Interval} (pos : 0 < i.hi) {x y : R} :
    toCoded e i x ≤ toCoded e i y ↔ x ≤ y := by
  have one := unit e pos
  have up := e.le (Rat.le_of_lt pos)
  have down := e.le (Rat.le_of_lt (Rat.inv_pos.mpr pos))
  rw [e.zero] at up down
  constructor <;> intro h
  · have := OrderedRing.mul_le_mul_of_nonneg_left h up
    have cancel (z : R) : e.cast i.hi * toCoded e i z = z - e.cast i.lo := by
      unfold toCoded
      grind
    rw [cancel, cancel] at this
    grind
  · exact OrderedRing.mul_le_mul_of_nonneg_left (by grind) down

theorem inside_iff {coding : Box} (pos : Positive coding) (w : Box) (x : Point R) :
    Inside e.cast (codeBox coding w) (coordinates e coding x) ↔ Inside e.cast w x := by
  simp only [Inside, codeBox, encode, coordinates, Point.map, ← toCoded_cast,
    toCoded_le e pos.1, toCoded_le e pos.2.1, toCoded_le e pos.2.2]

end Coordinates

private theorem proper_of_coded {coding w : Box} (pos : Positive coding)
    (h : Proper (codeBox coding w)) : Proper w := by
  have axis {i : Interval} (hi : 0 < i.hi) {u v : Rat}
      (le : (u - i.lo) / i.hi ≤ (v - i.lo) / i.hi) : u ≤ v := by
    have cast (z : Rat) : toCoded rationals i z = (z - i.lo) / i.hi := toCoded_cast rationals i z
    exact (toCoded_le rationals hi).mp (by rw [cast, cast]; exact le)
  exact ⟨axis pos.1 h.1, axis pos.2.1 h.2.1, axis pos.2.2 h.2.2⟩

/-- What the study keeps of its source. -/
structure Coded (s : Source) (d : Derived) : Prop where
  positive : Positive d.coding
  box : d.study.box = codeBox d.coding s.window
  points : ∀ i, d.study.points i = encode d.coding (d.batches i).levels
  center : d.center = encode d.coding (s.settings.map Setting.value)
  limit : ∃ t, quantile (d.n-10) = some t ∧ d.study.limit = some ⟨s.side,s.limit,t⟩
  rows : Aggregates (List.ofFn d.batches) s.rows

theorem derive_coded {s : Source} {d : Derived} (h : derive s = some d) : Coded s d := by
  have rows := (derive_sound h).1
  simp [derive, Option.bind_eq_some_iff] at h
  obtain ⟨batches,_,t,ht,a,ha,b,hb,c,hc,rfl⟩ := h
  refine ⟨?_, rfl, fun _ => rfl, rfl, ⟨t,ht,rfl⟩, rows⟩
  change Positive ((factorialBasis (batches.map Batch.levels)).getD ⟨a,b,c⟩)
  cases shape : factorialBasis (batches.map Batch.levels)
  case some coding => exact factorialBasis_pos shape
  cases batches with
  | nil => cases ha
  | cons first rest =>
    have half {p : Prop} [Decidable p] {lo hi : Rat} {mid : Rat} {i : Interval}
        (le : p → lo < hi)
        (eq : (guard p : Option Unit).bind (fun _ => some ⟨mid,(hi-lo)/2⟩) = some i) :
        0 < i.hi := by
      by_cases hp : p
      · simp only [guard, hp, ↓reduceIte] at eq
        cases eq
        have := le hp
        show 0 < (hi-lo)/2
        grind
      · simp only [guard, hp, ↓reduceIte] at eq
        cases eq
    exact ⟨half id ha, half id hb, half id hc⟩

variable {R : Type} [CommRing R] [LE R] [LT R] (e : Embedding R)

/-- On each axis some run lies at or below `x` and some run at or above it. -/
def Covered (rows : List Run) (x : Point R) : Prop :=
  let within := fun (f : Point Rat → Rat) (z : R) =>
    (∃ r ∈ rows, e.cast (f r.levels) ≤ z) ∧ (∃ r ∈ rows, z ≤ e.cast (f r.levels))
  within Point.a x.a ∧ within Point.b x.b ∧ within Point.c x.c

/-- The guarantees at one point `x` in natural units, for the model `m` fitted in coded units. -/
structure Cleared (s : Source) (d : Derived) (m : Model) (t : Interval) (x : Point R) : Prop where
  covered : Covered e s.rows x
  supported : Supported e m (coordinates e d.coding x)
  training : ∃ i, leverage (liftM e.cast m.inv.matrix) (features (coordinates e d.coding x)) ≤
    leverage (liftM e.cast m.inv.matrix)
      (features (coordinates e d.coding ((d.batches i).levels.map e.cast)))
  clears : ∀ u, e.cast t.lo ≤ u → u ≤ e.cast t.hi →
    ClearsAt e m ⟨s.side,s.limit,t⟩ (coordinates e d.coding x) u
  /-- The bound needs a square root of the prediction variance, which `R` need not have. -/
  strict : ∀ u root, e.cast t.lo ≤ u → u ≤ e.cast t.hi → 0 ≤ root →
    root*root = e.cast m.variance *
      (1 + leverage (liftM e.cast m.inv.matrix) (features (coordinates e d.coding x))) →
    u*root < margin s.side (e.cast s.limit)
      (dot (features (coordinates e d.coding x)) (liftV e.cast m.b))

/-- An accepted study, stated on the source's own box. -/
structure Physical (s : Source) (d : Derived) (m : Model) : Prop where
  positive : Positive d.coding
  closed : Proper s.window
  setting : Inside id s.window (s.settings.map Setting.value)
  center : d.center = encode d.coding (s.settings.map Setting.value)
  box : d.study.box = codeBox d.coding s.window
  maps : ∀ x, Inside e.cast d.study.box (coordinates e d.coding x) ↔ Inside e.cast s.window x
  onto : ∀ z, Inside e.cast d.study.box z →
    ∃ x, Inside e.cast s.window x ∧ coordinates e d.coding x = z
  clear : ∃ t, quantile (d.n-10) = some t ∧ ∀ x, Inside e.cast s.window x → Cleared e s d m t x

private theorem Aggregates.levels {batches : List Batch} {rows : List Run}
    (h : Aggregates batches rows) {b : Batch} (hb : b ∈ batches) :
    ∃ r ∈ rows, r.levels = b.levels := by
  obtain ⟨groups,rfl,perm,sound,-,-⟩ := h
  obtain ⟨p,hp,rfl⟩ := List.mem_map.mp hb
  obtain ⟨r,hr⟩ := List.exists_mem_of_ne_nil _ (sound p hp).nonempty
  exact ⟨r, perm.mem_iff.mp (List.mem_flatMap.mpr ⟨p,hp,hr⟩), (sound p hp).levels r hr⟩

variable [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

private theorem covered {s : Source} {d : Derived} (kept : Coded s d) {x : Point R}
    (h : InRanges e d.study (coordinates e d.coding x)) : Covered e s.rows x := by
  have run (i) : ∃ r ∈ s.rows, r.levels = (d.batches i).levels :=
    kept.rows.levels (List.mem_ofFn.mpr ⟨i,rfl⟩)
  simp only [InRanges, kept.points, encode, coordinates, ← toCoded_cast,
    toCoded_le e kept.positive.1, toCoded_le e kept.positive.2.1,
    toCoded_le e kept.positive.2.2] at h
  have below {f : Point Rat → Rat} {z : R} : (∃ i, e.cast (f (d.batches i).levels) ≤ z) →
      ∃ r ∈ s.rows, e.cast (f r.levels) ≤ z := by
    rintro ⟨i,le⟩
    obtain ⟨r,hr,eq⟩ := run i
    exact ⟨r, hr, by rw [eq]; exact le⟩
  have above {f : Point Rat → Rat} {z : R} : (∃ i, z ≤ e.cast (f (d.batches i).levels)) →
      ∃ r ∈ s.rows, z ≤ e.cast (f r.levels) := by
    rintro ⟨i,le⟩
    obtain ⟨r,hr,eq⟩ := run i
    exact ⟨r, hr, by rw [eq]; exact le⟩
  exact ⟨⟨below h.1.1, above h.1.2⟩, ⟨below h.2.1.1, above h.2.1.2⟩,
    ⟨below h.2.2.1, above h.2.2.2⟩⟩

/-- Acceptance of the coded box holds at every point of the source's box. The coding enters only
through `Coded`. -/
theorem Coded.physical {s : Source} {d : Derived} (kept : Coded s d) {m : Model} {ex : Exhibit}
    (ok : BoxResult e d.study m ex .accept) : Physical e s d m := by
  have maps (x : Point R) :
      Inside e.cast d.study.box (coordinates e d.coding x) ↔ Inside e.cast s.window x := by
    rw [kept.box]
    exact inside_iff e kept.positive _ x
  have closed : Proper s.window := proper_of_coded kept.positive (kept.box ▸ ok.1)
  refine ⟨kept.positive, closed, ?_, kept.center, kept.box, maps, fun z hz => ?_, ?_⟩
  · simp only [Proper, Source.window, Point.map] at closed
    simp only [Inside, Source.window, Point.map, id]
    grind
  · have back := coordinates_natural e kept.positive z
    exact ⟨natural e d.coding z, (maps _).mp (back.symm ▸ hz), back⟩
  · obtain ⟨t,ht,limit⟩ := kept.limit
    refine ⟨t, ht, fun x hx => ?_⟩
    have inside := (maps x).mpr hx
    obtain ⟨i,train⟩ := training_bound e ok _ inside
    obtain ⟨_,fit,l,hl,lo,_,claim⟩ := ok
    cases limit.symm.trans hl
    obtain ⟨ranges,support,clears⟩ := claim _ inside
    refine ⟨covered e kept ranges, support, ⟨i, ?_⟩, clears, fun u root hu hv nonneg square => ?_⟩
    · rw [coordinates_cast, ← kept.points, ← cast_features]
      exact train
    · exact (above_iff _ u _ root (le_trans lo hu) nonneg square).mp (clears u hu hv)

theorem Agreement.physical {raw observed cert : String} {r : Replay} {k : Claim}
    (h : Agreement e raw observed cert r k) : Physical e r.input r.data r.proof.model :=
  (derive_coded h.derived).physical e h.box

/-- Every successful live claim holds on the whole closed box `value ± width` of its source. -/
theorem claim_physical {raw observed cert : String} {r : Replay} {k : Claim}
    (h : decode raw observed cert = some r) (ok : r.claim r.result = some k) :
    parse source (tokens raw) = some r.input ∧ Physical e r.input r.data r.proof.model :=
  have checked := agreement_sound e raw observed cert r k h ok
  ⟨checked.input, checked.physical e⟩

/-- The same for every published exit code other than `reject` and `withheld`. -/
theorem verdict_physical {raw observed cert name : String} {code : UInt32}
    (result : verdict raw observed cert = (name, code)) (parsed : code ≠ 1) (matched : code ≠ 2) :
    ∃ r k, Agreement e raw observed cert r k ∧ Published name code k r.proof.model.H ∧
      Physical e r.input r.data r.proof.model := by
  obtain ⟨r,k,checked,info,_⟩ := verdict_sound e raw observed cert name code result parsed matched
  exact ⟨r, k, checked, info, checked.physical e⟩

end Spike.Linear.Live
