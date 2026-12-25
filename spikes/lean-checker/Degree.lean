import Surface
import Bernstein

open Std Lean.Grind
namespace Spike.Linear

variable {n : Nat} {R : Type} [CommRing R]

inductive FieldKind where | support | margin | gap

def field (b : Vec 10 R) (B : Mat 10 10 R) (side : Side) (limit t variance H : R)
    (kind : FieldKind) (x : Point R) : R :=
  match kind with
  | .support => H - leverage B (features x)
  | .margin => Spike.margin side limit (dot (features x) b)
  | .gap =>
    let m := Spike.margin side limit (dot (features x) b)
    m*m - t*t*(variance*(1+leverage B (features x)))

def Separate (f : Point R → R) : Prop :=
  (∀ y z, Quartic (fun x => f ⟨x,y,z⟩)) ∧
  (∀ x z, Quartic (fun y => f ⟨x,y,z⟩)) ∧
  (∀ x y, Quartic (fun z => f ⟨x,y,z⟩))

private def Quadratic (f : R → R) : Prop := ∃ a b c : R, ∀ x, f x = a + b*x + c*x*x

private theorem quadratic_dot (f : R → Vec n R) (hf : ∀ i, Quadratic (fun x => f x i))
    (w : Vec n R) : Quadratic (fun x => dot (f x) w) := by
  induction n with
  | zero =>
    refine ⟨0, 0, 0, fun x => ?_⟩
    simp only [dot, total]
    grind
  | succ n ih =>
    obtain ⟨a,b,c,h⟩ := hf 0
    obtain ⟨d,e,k,ht⟩ := ih (fun x i => f x i.succ) (fun i => hf i.succ) (fun i => w i.succ)
    refine ⟨a * w 0 + d, b * w 0 + e, c * w 0 + k, fun x => ?_⟩
    simp only [dot, total, h]
    simp only [dot] at ht
    rw [ht]
    grind

private theorem quartic_dot (f g : R → Vec n R) (hf : ∀ i, Quadratic (fun x => f x i))
    (hg : ∀ i, Quadratic (fun x => g x i)) : Quartic (fun x => dot (f x) (g x)) := by
  induction n with
  | zero =>
    refine ⟨0, 0, 0, 0, 0, fun x => ?_⟩
    simp only [dot, total]
    grind
  | succ n ih =>
    obtain ⟨a,b,c,h⟩ := hf 0
    obtain ⟨u,v,w,h'⟩ := hg 0
    obtain ⟨d,e,k,l,m,ht⟩ := ih (fun x i => f x i.succ) (fun x i => g x i.succ)
      (fun i => hf i.succ) (fun i => hg i.succ)
    refine ⟨a*u+d, a*v+b*u+e, a*w+b*v+c*u+k, b*w+c*v+l, c*w+m, fun x => ?_⟩
    simp only [dot, total, h, h']
    simp only [dot] at ht
    rw [ht]
    grind

private def Affine (f : R → R) : Prop := ∃ a b : R, ∀ x, f x = a + b*x

private theorem fixed (u : R) : Affine (fun _ : R => u) := ⟨u,0, fun x => by grind⟩

private theorem Affine.quadratic {f : R → R} (hf : Affine f) : Quadratic f := by
  obtain ⟨a,b,h⟩ := hf
  exact ⟨a,b,0, fun x => by grind⟩

private theorem Affine.mul {f g : R → R} (hf : Affine f) (hg : Affine g) :
    Quadratic (fun x => f x * g x) := by
  obtain ⟨a,b,h⟩ := hf
  obtain ⟨u,v,k⟩ := hg
  exact ⟨a*u,a*v+b*u,b*v, fun x => by grind⟩

private theorem quadratic_features {a b c : R → R}
    (ha : Affine a) (hb : Affine b) (hc : Affine c) (i : Fin 10) :
    Quadratic (fun x => features ⟨a x, b x, c x⟩ i) := by
  match i with
  | ⟨0,_⟩ => exact (fixed (1 : R)).quadratic
  | ⟨1,_⟩ => exact ha.quadratic
  | ⟨2,_⟩ => exact hb.quadratic
  | ⟨3,_⟩ => exact hc.quadratic
  | ⟨4,_⟩ => exact ha.mul hb
  | ⟨5,_⟩ => exact ha.mul hc
  | ⟨6,_⟩ => exact hb.mul hc
  | ⟨7,_⟩ => exact ha.mul ha
  | ⟨8,_⟩ => exact hb.mul hb
  | ⟨9,_⟩ => exact hc.mul hc
  | ⟨_+10,h⟩ => contradiction

private theorem quadratic_margin (side : Side) (limit : R) {f : R → R} (hf : Quadratic f) :
    Quadratic (fun x => Spike.margin side limit (f x)) := by
  obtain ⟨a,b,c,h⟩ := hf
  cases side <;> simp only [Spike.margin]
  · exact ⟨limit-a,-b,-c, fun x => by grind⟩
  · exact ⟨a-limit,b,c, fun x => by grind⟩

private theorem field_line (b : Vec 10 R) (B : Mat 10 10 R) (side : Side)
    (limit t variance H : R) (kind : FieldKind) {u v w : R → R}
    (hu : Affine u) (hv : Affine v) (hw : Affine w) :
    Quartic (fun x => field b B side limit t variance H kind ⟨u x,v x,w x⟩) := by
  let f := fun x => features ⟨u x,v x,w x⟩
  have hf : ∀ i, Quadratic (fun x => f x i) := quadratic_features hu hv hw
  have hB (i : Fin 10) : Quadratic (fun x => mv B (f x) i) := by
    simp only [mv, dot_comm (B i)]
    exact quadratic_dot f hf (B i)
  have hs : Quartic (fun x => leverage B (f x)) := quartic_dot f (fun x => mv B (f x)) hf hB
  obtain ⟨a,c,d,hm⟩ := quadratic_margin side limit (quadratic_dot f hf b)
  obtain ⟨p,q,r,s,k,hs⟩ := hs
  simp only [f] at hm hs
  cases kind <;> simp only [field, hm, hs]
  · exact ⟨H-p,-q,-r,-s,-k, fun x => by grind⟩
  · exact ⟨a,c,d,0,0, fun x => by grind⟩
  · let z := t*t*variance
    refine ⟨a*a-z*(1+p), a*c+c*a-z*q, a*d+c*c+d*a-z*r,
      c*d+d*c-z*s, d*d-z*k, fun x => ?_⟩
    unfold z
    grind

theorem field_degree (b : Vec 10 R) (B : Mat 10 10 R) (side : Side)
    (limit t variance H : R) (kind : FieldKind) :
    Separate (field b B side limit t variance H kind) := by
  have axis : Affine (fun x : R => x) := ⟨0,1, fun x => by grind⟩
  exact ⟨fun y z => field_line b B side limit t variance H kind axis (fixed y) (fixed z),
    fun x z => field_line b B side limit t variance H kind (fixed x) axis (fixed z),
    fun x y => field_line b B side limit t variance H kind (fixed x) (fixed y) axis⟩

end Spike.Linear
