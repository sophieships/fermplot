import SupportGap
import SOS

open Std Lean.Grind
namespace Spike.Linear

inductive Plan where
  | leaf
  | sos (support margin gap : List SquareTerm)
  | split (d : Axis) (cut : Rat) (l r : Plan)

def tests (m : Model) (l : Threshold) (t : Rat) (w : Box) : Bool :=
  let B := Vector.ofFn fun i => Vector.ofFn (m.inv.matrix i)
  let t2 := t*t
  let s := samples w fun p =>
    let q := Vector.ofFn (features p)
    let v : Vec 10 Rat := fun i => q[i]
    let h := leverage (fun i j => B[i][j]) v
    let r := margin l.side l.value (dot v m.b)
    (m.H - h, r, r*r - t2*(m.variance*(1+h)))
  (boundedOn s false (·.1) || gapBound m.inv.matrix m.H w 0) &&
    boundedOn s true (·.2.1) && boundedOn s true (·.2.2)

theorem tests_eq (m : Model) (l : Threshold) (t : Rat) (w : Box) :
    tests m l t w =
      let f := field m.b m.inv.matrix l.side l.value t m.variance m.H
      (bounded w false (f .support) || gapBound m.inv.matrix m.H w 0) &&
        bounded w true (f .margin) && bounded w true (f .gap) := by
  simp [tests, boundedOn_samples]
  rfl

def covers (m : Model) (l : Threshold) (t : Rat) (w : Box) : Plan → Bool
  | .leaf => tests m l t w
  | .sos a b c =>
    sosField m l t .support w false a &&
    sosField m l t .margin w true b &&
    sosField m l t .gap w true c
  | .split d cut a b =>
    covers m l t (left w d cut) a && covers m l t (right w d cut) b

def wellSplit (w : Box) : Plan → Bool
  | .leaf | .sos .. => true
  | .split d cut a b =>
    decide ((axis w d).lo < cut ∧ cut < (axis w d).hi) &&
      wellSplit (left w d cut) a && wellSplit (right w d cut) b

variable {R : Type} [CommRing R] [LE R] [LT R] (e : Embedding R)

def Supported (m : Model) (x : Point R) : Prop :=
  leverage (liftM e.cast m.inv.matrix) (features x) ≤ e.cast m.H

def ClearsAt (m : Model) (l : Threshold) (x : Point R) (t : R) : Prop :=
  Above (margin l.side (e.cast l.value) (dot (features x) (liftV e.cast m.b))) t
    (e.cast m.variance * (1 + leverage (liftM e.cast m.inv.matrix) (features x)))

private theorem cast_field (m : Model) (l : Threshold) (t : Rat) (k : FieldKind) (x : Point Rat) :
    e.cast (field m.b m.inv.matrix l.side l.value t m.variance m.H k x) =
      field (liftV e.cast m.b) (liftM e.cast m.inv.matrix) l.side (e.cast l.value)
        (e.cast t) (e.cast m.variance) (e.cast m.H) k (x.map e.cast) := by
  cases k <;> cases l.side <;>
    simp only [field, margin, cast_dot, cast_leverage, cast_features,
      e.sub, e.add, e.one, e.mul]

variable [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

theorem tests_sound (m : Model) (l : Threshold) (t : Rat) (w : Box) (hw : Proper w)
    (ok : tests m l t w) (x : Point R) (hx : Inside e.cast w x) :
    Supported e m x ∧ ClearsAt e m l x (e.cast t) := by
  simp only [tests_eq, Bool.and_eq_true] at ok
  have sign (kind : FieldKind) (strict : Bool) :=
    fun h => bounded_sound e w hw strict _ _ (field_degree ..) (cast_field e m l t kind) h x hx
  have hs : Supported e m x := by
    rcases Bool.or_eq_true_iff.mp ok.1.1 with coeff | algebra
    · have h := sign .support false coeff
      simp only [field, Sign, Bool.false_eq_true, ↓reduceIte] at h
      unfold Supported
      grind
    · have h := gapBound_sound e _ _ _ _ algebra x hx
      rw [e.zero] at h
      unfold Supported
      grind
  have hm := sign .margin true ok.1.2
  have hg := sign .gap true ok.2
  simp only [field, Sign, ↓reduceIte] at hm hg
  unfold ClearsAt Above
  exact ⟨hs, hm, by grind⟩

theorem covers_sound (m : Model) (l : Threshold) (t : Rat) (w : Box) (p : Plan)
    (hw : Proper w) (valid : wellSplit w p) (ok : covers m l t w p)
    (x : Point R) (hx : Inside e.cast w x) :
    Supported e m x ∧ ClearsAt e m l x (e.cast t) := by
  induction p generalizing w with
  | leaf => exact tests_sound e _ _ _ _ hw ok x hx
  | sos a b c =>
    simp only [covers, Bool.and_eq_true] at ok
    have hs := sosField_sound e m l t .support w hw false a ok.1.1 x hx
    have hm := sosField_sound e m l t .margin w hw true b ok.1.2 x hx
    have hg := sosField_sound e m l t .gap w hw true c ok.2 x hx
    simp only [field, Sign, Bool.false_eq_true, ↓reduceIte] at hs hm hg
    unfold Supported ClearsAt Above
    exact ⟨by grind, hm, by grind⟩
  | split d cut a b iha ihb =>
    simp only [wellSplit, Bool.and_eq_true, decide_eq_true_eq] at valid
    simp only [covers, Bool.and_eq_true] at ok
    have cutOk := valid.1.1
    have both : Proper (left w d cut) ∧ Proper (right w d cut) := by
      cases d <;> simp only [Proper, left, right, replace, axis] at hw cutOk ⊢ <;> grind
    rcases (children e w d cut cutOk x).mp hx with hl | hr
    · exact iha _ both.1 valid.1.2 ok.1 hl
    · exact ihb _ both.2 valid.2 ok.2 hr

end Spike.Linear
