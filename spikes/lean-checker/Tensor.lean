import Degree
import Bernstein
import Linear
open Std Lean.Grind

namespace Spike.Linear

abbrev Proper (b : Box) := b.a.lo ≤ b.a.hi ∧ b.b.lo ≤ b.b.hi ∧ b.c.lo ≤ b.c.hi

private def nodes (w : Interval) : Vector Rat 5 :=
  let r := step w
  #v[w.lo, w.lo + r, w.lo + 2*r, w.lo + 3*r, w.lo + 4*r]

-- A function-valued grid recomputes the preceding axis at every lookup.
abbrev Grid (α : Type) := Vector (Vector (Vector α 5) 5) 5

private def tab (f : Fin 5 → Fin 5 → Fin 5 → α) : Grid α :=
  Vector.ofFn fun i => Vector.ofFn fun j => Vector.ofFn (f i j)

private def get (s : Grid α) (i j k : Fin 5) := s[i][j][k]

private theorem get_tab (f : Fin 5 → Fin 5 → Fin 5 → α) (i j k : Fin 5) :
    get (tab f) i j k = f i j k := by
  simp [get, tab]

def samples (w : Box) (f : Point Rat → α) : Grid α :=
  let a := nodes w.a
  let b := nodes w.b
  let c := nodes w.c
  tab fun i j k => f ⟨a[i], b[j], c[k]⟩

private def transform (v : Vec 5 Rat) (i : Fin 5) := ctrl i (v 0) (v 1) (v 2) (v 3) (v 4)

private def controls (s : Fin 5 → Fin 5 → Fin 5 → Rat) : Grid Rat :=
  let rows := tab fun i j k => transform (fun n => s n j k) i
  let slabs := tab fun i j k => transform (fun n => get rows i n k) j
  tab fun i j => transform (get slabs i j)

private def signs (c : Grid Rat) (strict : Bool) : Bool :=
  decide (∀ i j k : Fin 5, if strict then 0 < get c i j k else 0 ≤ get c i j k)

def boundedOn (s : Grid α) (strict : Bool) (pick : α → Rat) : Bool :=
  signs (controls fun i j k => pick (get s i j k)) strict

def bounded (w : Box) (strict : Bool) (f : Point Rat → Rat) : Bool :=
  boundedOn (samples w f) strict id

theorem boundedOn_samples (w : Box) (strict : Bool) (f : Point Rat → α) (pick : α → Rat) :
    boundedOn (samples w f) strict pick = bounded w strict (fun p => pick (f p)) := by
  simp only [bounded, boundedOn, samples, get_tab, id]

variable {R : Type} [CommRing R] [LE R] [LT R] (e : Embedding R)

private theorem ctrl_map (i : Fin 5) (a b c d k : Rat) :
    e.cast (ctrl i a b c d k) = ctrl i (e.cast a) (e.cast b) (e.cast c) (e.cast d) (e.cast k) := by
  unfold ctrl
  split <;> simp only [e.sub, e.add, e.mul, cast_nat e]

private theorem coeff_map (w : Interval) (i : Fin 5) (f : Rat → Rat) (g : R → R)
    (h : ∀ x, e.cast (f x) = g (e.cast x)) :
    e.cast (coeff rationals w i f) = coeff e w i g := by
  simp only [coeff, ctrl_map, rationals, id, h]

omit [LE R] [LT R] in
private theorem ctrl_closed (i : Fin 5) {f g h u v : R → R}
    (hf : Quartic f) (hg : Quartic g) (hh : Quartic h) (hu : Quartic u) (hv : Quartic v) :
    Quartic fun x => ctrl i (f x) (g x) (h x) (u x) (v x) := by
  obtain ⟨a,b,c,d,k,hf⟩ := hf
  obtain ⟨l,m,n,o,p,hg⟩ := hg
  obtain ⟨q,r,s,t,w,hh⟩ := hh
  obtain ⟨a',b',c',d',k',hu⟩ := hu
  obtain ⟨l',m',n',o',p',hv⟩ := hv
  refine ⟨ctrl i a l q a' l', ctrl i b m r b' m', ctrl i c n s c' n',
    ctrl i d o t d' o', ctrl i k p w k' p', fun x => ?_⟩
  simp only [hf, hg, hh, hu, hv]
  unfold ctrl
  split <;> grind

private theorem coeff_closed (w : Interval) (i : Fin 5) (f : R → R → R)
    (h : ∀ x, Quartic (f x)) : Quartic fun y => coeff e w i (fun x => f x y) :=
  ctrl_closed i (h _) (h _) (h _) (h _) (h _)

variable [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

theorem bounded_sound (w : Box) (hw : Proper w) (strict : Bool) (f : Point Rat → Rat)
    (g : Point R → R) (degree : Separate g)
    (lift : ∀ x, e.cast (f x) = g (x.map e.cast)) (ok : bounded w strict f)
    (p : Point R) (hp : Inside e.cast w p) : Sign strict (g p) := by
  refine coeff_sound e w.a strict (fun x => g ⟨x,p.b,p.c⟩) (degree.1 _ _) hw.1 ?_ p.a hp.1
  intro i
  let row := fun y z => coeff e w.a i (fun x => g ⟨x,y,z⟩)
  refine coeff_sound e w.b strict (fun y => row y p.c) (coeff_closed e w.a i
    (fun x y => g ⟨x,y,p.c⟩) (fun x => degree.2.1 x _)) hw.2.1 ?_ p.b hp.2.1
  intro j
  refine coeff_sound e w.c strict (fun z => coeff e w.b j (fun y => row y z))
    (coeff_closed e w.b j row (fun y => coeff_closed e w.a i (fun x z => g ⟨x,y,z⟩)
      (fun x => degree.2.2 x y))) hw.2.2 ?_ p.c hp.2.2
  intro k
  let v := get (controls (get (samples w f))) i j k
  have eq : e.cast v =
      coeff e w.c k (fun z => coeff e w.b j (fun y => row y z)) := by
    simp only [v, controls, samples, get_tab, transform]
    change e.cast (coeff rationals w.c k (fun z => coeff rationals w.b j
      (fun y => coeff rationals w.a i (fun x => f ⟨x,y,z⟩)))) = _
    refine coeff_map e _ _ _ _ (fun z => coeff_map e _ _ _ _ (fun y =>
      coeff_map e _ _ _ (fun x => g ⟨x, e.cast y, e.cast z⟩) (fun x => lift ⟨x,y,z⟩)))
  rw [← eq]
  have h := (_root_.of_decide_eq_true ok) i j k
  cases strict
  · simpa only [Sign, Bool.false_eq_true, ↓reduceIte, e.zero] using
      e.le (show 0 ≤ v from h)
  · simpa only [Sign, ↓reduceIte, e.zero] using e.lt (show 0 < v from h)

end Spike.Linear
