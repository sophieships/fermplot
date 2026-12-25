import BoxModel

open Std Lean.Grind
namespace Spike.Linear

/-- One weighted square: `free` is `weight * (coeff · features)^2`, and `axis d` is
`weight * (x_d - lo) * (hi - x_d) * (c₀ + c₁ a + c₂ b + c₃ c)^2` on the box being checked. -/
inductive SquareTerm where
  | free (weight : Rat) (coeff : Vec 10 Rat)
  | axis (d : Axis) (weight : Rat) (coeff : Vec 4 Rat)

def SquareTerm.weight : SquareTerm → Rat
  | .free k _ => k
  | .axis _ k _ => k

def coordinate {α : Type} (x : Point α) : Axis → α
  | .a => x.a
  | .b => x.b
  | .c => x.c

variable {R : Type} [CommRing R]

def affine (c : Vec 4 R) (x : Point R) : R := c 0 + c 1*x.a + c 2*x.b + c 3*x.c

-- `q` is `features x`, passed separately so the checker computes it once per node.
def SquareTerm.value (cast : Rat → R) (w : Box) (x : Point R) (q : Vec 10 R) : SquareTerm → R
  | .free k c =>
    let s := dot q (liftV cast c)
    cast k * (s*s)
  | .axis d k c =>
    let u := coordinate x d
    let s := affine (liftV cast c) x
    cast k * ((u - cast (Spike.axis w d).lo) * (cast (Spike.axis w d).hi - u) * (s*s))

def squareSum (cast : Rat → R) (w : Box) (x : Point R) (q : Vec 10 R) : List SquareTerm → R
  | [] => 0
  | t :: ts => t.value cast w x q + squareSum cast w x q ts

def residual (w : Box) (terms : List SquareTerm) (f : Point Rat → Rat) (p : Point Rat) : Rat :=
  let q := Vector.ofFn (features p)
  f p - squareSum id w p (fun i => q[i]) terms

def weightsOk (terms : List SquareTerm) : Bool := terms.all fun t => decide (0 ≤ t.weight)

def sosCheck (w : Box) (strict : Bool) (terms : List SquareTerm) (f : Point Rat → Rat) : Bool :=
  weightsOk terms && bounded w strict (residual w terms f)

/-- `sosCheck` on a model field, with the inverse matrix and the features tabulated. -/
def sosField (m : Model) (l : Threshold) (t : Rat) (kind : FieldKind) (w : Box) (strict : Bool)
    (terms : List SquareTerm) : Bool :=
  let B := Vector.ofFn fun i => Vector.ofFn (m.inv.matrix i)
  weightsOk terms && bounded w strict fun p =>
    let q := Vector.ofFn (features p)
    let v : Vec 10 Rat := fun i => q[i]
    let h := fun (_ : Unit) => leverage (fun i j => B[i][j]) v
    let r := fun (_ : Unit) => margin l.side l.value (dot v m.b)
    let f := match kind with
      | .support => m.H - h ()
      | .margin => r ()
      | .gap => let r := r (); r*r - t*t*(m.variance*(1 + h ()))
    f - squareSum id w p v terms

theorem sosField_eq (m : Model) (l : Threshold) (t : Rat) (kind : FieldKind) (w : Box)
    (strict : Bool) (terms : List SquareTerm) :
    sosField m l t kind w strict terms =
      sosCheck w strict terms (field m.b m.inv.matrix l.side l.value t m.variance m.H kind) := by
  cases kind <;> simp [sosField, sosCheck] <;> rfl

private def Quad (f : R → R) : Prop := ∃ a b c : R, ∀ x, f x = a + b*x + c*x*x

private theorem fixed (v : R) : Quad fun _ => v := ⟨v, 0, 0, fun x => by grind⟩

private theorem moving (lo hi : R) : Quad fun u => (u - lo) * (hi - u) :=
  ⟨0 - lo*hi, lo + hi, 0 - 1, fun x => by grind⟩

private theorem slab (k p s : R) {g l : R → R} (hg : Quad g) (hl : ∀ x, l x = p + s*x) :
    Quartic fun x => k * (g x * (l x * l x)) := by
  obtain ⟨a, b, c, hg⟩ := hg
  refine ⟨k*(a*p*p), k*(2*a*p*s + b*p*p), k*(a*s*s + 2*b*p*s + c*p*p),
    k*(b*s*s + 2*c*p*s), k*(c*s*s), fun x => ?_⟩
  simp only [hg, hl]
  grind

private theorem scaled (k : R) {f g : R → R} (hf : Quartic f) (h : ∀ x, g x = k * f x) :
    Quartic g := by
  obtain ⟨a, b, c, d, m, hf⟩ := hf
  exact ⟨k*a, k*b, k*c, k*d, k*m, fun x => by rw [h, hf]; grind⟩

private theorem Quartic.add {f g : R → R} (hf : Quartic f) (hg : Quartic g) :
    Quartic fun x => f x + g x := by
  obtain ⟨a, b, c, d, k, hf⟩ := hf
  obtain ⟨p, q, r, s, t, hg⟩ := hg
  exact ⟨a+p, b+q, c+r, d+s, k+t, fun x => by simp only [hf, hg]; grind⟩

private theorem Quartic.sub {f g : R → R} (hf : Quartic f) (hg : Quartic g) :
    Quartic fun x => f x - g x := by
  obtain ⟨a, b, c, d, k, hf⟩ := hf
  obtain ⟨p, q, r, s, t, hg⟩ := hg
  exact ⟨a-p, b-q, c-r, d-s, k-t, fun x => by simp only [hf, hg]; grind⟩

theorem term_degree (cast : Rat → R) (w : Box) (t : SquareTerm) :
    Separate fun x => t.value cast w x (features x) := by
  cases t with
  | free k c =>
    have h := field_degree (liftV cast c) (fun _ _ => 0) .lower 0 0 0 0 .gap
    have eq (x : Point R) : (SquareTerm.free k c).value cast w x (features x) =
        cast k * field (liftV cast c) (fun _ _ => 0) .lower 0 0 0 0 .gap x := by
      simp only [SquareTerm.value, field, margin]
      grind
    exact ⟨fun y z => scaled _ (h.1 y z) fun _ => eq _,
      fun x z => scaled _ (h.2.1 x z) fun _ => eq _,
      fun x y => scaled _ (h.2.2 x y) fun _ => eq _⟩
  | axis d k c =>
    let v := liftV cast c
    have la (y z x : R) : affine v ⟨x,y,z⟩ = (v 0 + v 2*y + v 3*z) + v 1*x := by
      simp only [affine]; grind
    have lb (x z y : R) : affine v ⟨x,y,z⟩ = (v 0 + v 1*x + v 3*z) + v 2*y := by
      simp only [affine]; grind
    have lc (x y z : R) : affine v ⟨x,y,z⟩ = (v 0 + v 1*x + v 2*y) + v 3*z := rfl
    have still (u : R) := fixed ((u - cast (axis w d).lo) * (cast (axis w d).hi - u))
    cases d
    · exact ⟨fun y z => slab _ _ _ (moving _ _) (la y z), fun x z => slab _ _ _ (still x) (lb x z),
        fun x y => slab _ _ _ (still x) (lc x y)⟩
    · exact ⟨fun y z => slab _ _ _ (still y) (la y z), fun x z => slab _ _ _ (moving _ _) (lb x z),
        fun x y => slab _ _ _ (still y) (lc x y)⟩
    · exact ⟨fun y z => slab _ _ _ (still z) (la y z), fun x z => slab _ _ _ (still z) (lb x z),
        fun x y => slab _ _ _ (moving _ _) (lc x y)⟩

theorem squareSum_degree (cast : Rat → R) (w : Box) (terms : List SquareTerm) :
    Separate fun x => squareSum cast w x (features x) terms := by
  induction terms with
  | nil =>
    have zero : Quartic fun _ : R => (0 : R) := ⟨0, 0, 0, 0, 0, fun x => by grind⟩
    exact ⟨fun _ _ => zero, fun _ _ => zero, fun _ _ => zero⟩
  | cons t ts ih =>
    have h := term_degree cast w t
    exact ⟨fun y z => (h.1 y z).add (ih.1 y z), fun x z => (h.2.1 x z).add (ih.2.1 x z),
      fun x y => (h.2.2 x y).add (ih.2.2 x y)⟩

variable [LE R] [LT R] (e : Embedding R)

theorem cast_term (w : Box) (t : SquareTerm) (x : Point Rat) :
    e.cast (t.value id w x (features x)) =
      t.value e.cast w (x.map e.cast) (features (x.map e.cast)) := by
  cases t with
  | free k c => simp only [SquareTerm.value, e.mul, cast_dot, cast_features]; rfl
  | axis d k c =>
    cases d <;>
      simp only [SquareTerm.value, coordinate, affine, Point.map, liftV, id, e.mul, e.sub, e.add]

theorem cast_squareSum (w : Box) (terms : List SquareTerm) (x : Point Rat) :
    e.cast (squareSum id w x (features x) terms) =
      squareSum e.cast w (x.map e.cast) (features (x.map e.cast)) terms := by
  induction terms with
  | nil => exact e.zero
  | cons t ts ih => simp only [squareSum, e.add, cast_term, ih]

variable [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

private theorem square_nonneg (t : R) : 0 ≤ t*t := by
  rcases IsLinearOrder.le_total 0 t with h | h
  · exact OrderedRing.mul_nonneg h h
  · exact OrderedRing.mul_nonneg_of_nonpos_of_nonpos h h

theorem term_nonneg (w : Box) (t : SquareTerm) (ht : 0 ≤ t.weight) (x : Point R)
    (hx : Inside e.cast w x) : 0 ≤ t.value e.cast w x (features x) := by
  have hk := e.le ht
  rw [e.zero] at hk
  cases t with
  | free k c => exact OrderedRing.mul_nonneg hk (square_nonneg _)
  | axis d k c =>
    have side : e.cast (axis w d).lo ≤ coordinate x d ∧ coordinate x d ≤ e.cast (axis w d).hi := by
      cases d
      · exact hx.1
      · exact hx.2.1
      · exact hx.2.2
    exact OrderedRing.mul_nonneg hk (OrderedRing.mul_nonneg
      (OrderedRing.mul_nonneg (by grind) (by grind)) (square_nonneg _))

theorem squareSum_nonneg (w : Box) (terms : List SquareTerm) (ok : weightsOk terms)
    (x : Point R) (hx : Inside e.cast w x) : 0 ≤ squareSum e.cast w x (features x) terms := by
  induction terms with
  | nil => exact le_refl _
  | cons t ts ih =>
    simp only [weightsOk, List.all_cons, Bool.and_eq_true, decide_eq_true_eq] at ok
    have := term_nonneg e w t ok.1 x hx
    have := ih ok.2
    simp only [squareSum]
    grind

/-- The field is at least the weighted squares on the box, strictly so for a strict check. -/
theorem sosCheck_lower (w : Box) (hw : Proper w) (strict : Bool) (terms : List SquareTerm)
    (f : Point Rat → Rat) (g : Point R → R) (degree : Separate g)
    (lift : ∀ x, e.cast (f x) = g (x.map e.cast)) (ok : sosCheck w strict terms f)
    (x : Point R) (hx : Inside e.cast w x) :
    Sign strict (g x - squareSum e.cast w x (features x) terms) := by
  simp only [sosCheck, Bool.and_eq_true] at ok
  have h := squareSum_degree e.cast w terms
  refine bounded_sound e w hw strict _ (fun x => g x - squareSum e.cast w x (features x) terms)
    ⟨fun y z => (degree.1 y z).sub (h.1 y z), fun x z => (degree.2.1 x z).sub (h.2.1 x z),
      fun x y => (degree.2.2 x y).sub (h.2.2 x y)⟩ (fun p => ?_) ok.2 x hx
  simp only [residual, Fin.getElem_fin, Vector.getElem_ofFn, e.sub, lift]
  rw [← cast_squareSum]

theorem sosCheck_sound (w : Box) (hw : Proper w) (strict : Bool) (terms : List SquareTerm)
    (f : Point Rat → Rat) (g : Point R → R) (degree : Separate g)
    (lift : ∀ x, e.cast (f x) = g (x.map e.cast)) (ok : sosCheck w strict terms f)
    (x : Point R) (hx : Inside e.cast w x) : Sign strict (g x) := by
  have lower := sosCheck_lower e w hw strict terms f g degree lift ok x hx
  simp only [sosCheck, Bool.and_eq_true] at ok
  have := squareSum_nonneg e w terms ok.1 x hx
  cases strict <;> simp only [Sign, Bool.false_eq_true, ↓reduceIte] at lower ⊢ <;> grind

/-- A certificate signs only the field it names: a positive gap does not give a positive margin. -/
theorem sosField_sound (m : Model) (l : Threshold) (t : Rat) (kind : FieldKind) (w : Box)
    (hw : Proper w) (strict : Bool) (terms : List SquareTerm)
    (ok : sosField m l t kind w strict terms) (x : Point R) (hx : Inside e.cast w x) :
    Sign strict (field (liftV e.cast m.b) (liftM e.cast m.inv.matrix) l.side (e.cast l.value)
      (e.cast t) (e.cast m.variance) (e.cast m.H) kind x) := by
  rw [sosField_eq] at ok
  refine sosCheck_sound e w hw strict terms _ _ (field_degree ..) (fun p => ?_) ok x hx
  cases kind <;> cases l.side <;>
    simp only [field, margin, cast_dot, cast_leverage, cast_features, e.sub, e.add, e.one, e.mul]

end Spike.Linear
