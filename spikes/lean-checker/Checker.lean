import Bounds

open Std Lean.Grind
namespace Spike

inductive Axis where | a | b | c

def axis (b : Box) : Axis → Interval
  | .a => b.a
  | .b => b.b
  | .c => b.c

def replace (b : Box) (i : Interval) : Axis → Box
  | .a => { b with a := i }
  | .b => { b with b := i }
  | .c => { b with c := i }

def left (b : Box) (d : Axis) (r : Rat) := replace b ⟨(axis b d).lo, r⟩ d
def right (b : Box) (d : Axis) (r : Rat) := replace b ⟨r, (axis b d).hi⟩ d

inductive Tree where
  | leaf (center : Point Rat) (bound : Rat)
  | split (d : Axis) (cut : Rat) (l r : Tree)

def cover (p : Poly) (cap : Rat) (b : Box) : Tree → Bool
  | .leaf center bound => decide (bound ≤ cap) && leaf p b center bound
  | .split d cut l r =>
    decide ((axis b d).lo < cut ∧ cut < (axis b d).hi) &&
      cover p cap (left b d cut) l && cover p cap (right b d cut) r

variable {R : Type} [CommRing R] [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]
variable (e : Embedding R)

omit [OrderedRing R] in
theorem children (b : Box) (d : Axis) (cut : Rat) (hc : (axis b d).lo < cut ∧ cut < (axis b d).hi)
    (x : Point R) :
    Inside e.cast b x ↔ Inside e.cast (left b d cut) x ∨ Inside e.cast (right b d cut) x := by
  have := e.lt hc.1
  have := e.lt hc.2
  cases d <;> simp only [Inside, left, right, replace, axis] at * <;> grind

theorem cover_sound (p : Poly) (cap : Rat) (b : Box) (t : Tree)
    (ok : cover p cap b t) (x : Point R) (hx : Inside e.cast b x) :
    score p e.cast x ≤ e.cast cap := by
  induction t generalizing b with
  | leaf c bound =>
    simp only [cover, Bool.and_eq_true, decide_eq_true_eq] at ok
    exact le_trans (leaf_sound e p b c bound ok.2 x hx) (e.le ok.1)
  | split d cut l r ihl ihr =>
    simp only [cover, Bool.and_eq_true] at ok
    rcases (children e b d cut (of_decide_eq_true ok.1.1) x).mp hx with hl | hr
    · exact ihl _ ok.1.2 hl
    · exact ihr _ ok.2 hr

inductive Verdict where | accept | reject | unresolved
  deriving DecidableEq, Repr

inductive Side where | upper | lower
  deriving DecidableEq

structure Limit where
  side : Side
  value : Rat
  t : Rat
  s : Rat
  h : Interval
  deriving DecidableEq

def margin (side : Side) (limit value : R) : R :=
  match side with
  | .upper => limit - value
  | .lower => value - limit

def Strict (m t s h : R) : Prop := 0 < m ∧ t*t*(s*s)*(1+h) < m*m

def passes (m t s h : Rat) : Bool := decide (0 < m ∧ t*t*(s*s)*(1+h) < m*m)

def classify (v : Rat) : Option Limit → Verdict
  | none => .accept
  | some l =>
    let m := margin l.side l.value v
    if 0 ≤ l.t ∧ 0 ≤ l.s ∧ 0 ≤ l.h.lo ∧ l.h.lo ≤ l.h.hi then
      if passes m l.t l.s l.h.hi then .accept
      else if passes m l.t l.s l.h.lo then .unresolved
      else .reject
    else .reject

theorem sqrt_free (m t s h root : R) (ht : 0 ≤ t) (hs : 0 ≤ s)
    (hr : 0 ≤ root) (square : root*root = 1+h) :
    Strict m t s h ↔ t*s*root < m := by
  have hw := OrderedRing.mul_nonneg (OrderedRing.mul_nonneg ht hs) hr
  have he : (t*s*root)*(t*s*root) = t*t*(s*s)*(1+h) := by rw [← square]; grind
  unfold Strict
  rw [← he]
  constructor
  · rintro ⟨hm, hsq⟩
    apply not_le.mp
    intro hn'
    have := OrderedRing.mul_le_mul_of_nonneg_left hn' (le_of_lt hm)
    have := OrderedRing.mul_le_mul_of_nonneg_right hn' hw
    grind
  · intro hm
    have hpos := lt_of_le_of_lt hw hm
    have := OrderedRing.mul_le_mul_of_nonneg_left (le_of_lt hm) hw
    have := OrderedRing.mul_lt_mul_of_pos_right hm hpos
    grind

def MarginResult (v : R) (result : Verdict) : Option Limit → Prop
  | none => result = .accept
  | some l =>
    let m := margin l.side (e.cast l.value) v
    let valid := Strict m (e.cast l.t) (e.cast l.s)
    let lo := e.cast l.h.lo
    let hi := e.cast l.h.hi
    0 ≤ e.cast l.t ∧ 0 ≤ e.cast l.s ∧ 0 ≤ lo ∧ lo ≤ hi ∧
      match result with
      | .accept => ∀ h, lo ≤ h → h ≤ hi → valid h
      | .unresolved => valid lo ∧ ¬valid hi
      | .reject => False

omit [OrderedRing R] in
private theorem cast_pass (l : Limit) (v h : Rat) :
    passes (margin l.side l.value v) l.t l.s h ↔
    Strict (margin l.side (e.cast l.value) (e.cast v)) (e.cast l.t) (e.cast l.s) (e.cast h) := by
  have lt (x y : Rat) : e.cast x < e.cast y ↔ x < y :=
    ⟨fun hxy => not_le.mp fun hyx => (not_le.mpr hxy) (e.le hyx), fun hxy => e.lt hxy⟩
  simp only [passes, decide_eq_true_eq, Strict]
  rw [← lt 0, ← lt (_ * _) (_ * _)]
  cases l.side <;> simp only [margin, e.zero, e.one, e.add, e.sub, e.mul]

theorem classify_sound (v : Rat) (limit : Option Limit) (ok : classify v limit ≠ .reject) :
    MarginResult e (e.cast v) (classify v limit) limit := by
  cases limit with
  | none => rfl
  | some l =>
    simp only [classify] at ok ⊢
    split at ok
    · rename_i h
      rw [ite_eq_left h]
      have ht := e.le h.1
      have hs := e.le h.2.1
      have hl := e.le h.2.2.1
      rw [e.zero] at ht hs hl
      refine ⟨ht, hs, hl, e.le h.2.2.2, ?_⟩
      split at ok
      · rename_i upper
        rw [ite_eq_left upper]
        have good := (cast_pass e l v l.h.hi).mp upper
        intro z _ hz
        have ts := OrderedRing.mul_nonneg (OrderedRing.mul_nonneg ht ht)
          (OrderedRing.mul_nonneg hs hs)
        exact ⟨good.1, lt_of_le_of_lt (OrderedRing.mul_le_mul_of_nonneg_left
          (OrderedAdd.add_le_right 1 hz) ts) good.2⟩
      · rename_i upper
        rw [ite_eq_right upper]
        split at ok
        · rename_i lower
          rw [ite_eq_left lower]
          exact ⟨(cast_pass e l v l.h.lo).mp lower, fun g => upper ((cast_pass e l v l.h.hi).mpr g)⟩
        · grind
    · grind

structure Problem where
  revision : String
  units : Point String
  responseUnit : String
  poly : Poly
  box : Box
  limit : Option Limit
  deriving DecidableEq

structure Certificate where
  request : Problem
  witness : Point Rat
  value : Rat
  tree : Tree

def check (p : Problem) (c : Certificate) : Verdict :=
  if c.request = p ∧
    (p.box.a.lo ≤ c.witness.a ∧ c.witness.a ≤ p.box.a.hi) ∧
    (p.box.b.lo ≤ c.witness.b ∧ c.witness.b ≤ p.box.b.hi) ∧
    (p.box.c.lo ≤ c.witness.c ∧ c.witness.c ≤ p.box.c.hi) ∧
    score p.poly id c.witness = c.value ∧ cover p.poly c.value p.box c.tree then
    classify c.value p.limit
  else .reject

theorem sound (p : Problem) (c : Certificate) (ok : check p c ≠ .reject) :
    c.request = p ∧ Inside e.cast p.box (c.witness.map e.cast) ∧
    score p.poly e.cast (c.witness.map e.cast) = e.cast c.value ∧
    (∀ x, Inside e.cast p.box x → score p.poly e.cast x ≤ e.cast c.value) ∧
    MarginResult e (score p.poly e.cast (c.witness.map e.cast)) (check p c) p.limit := by
  unfold check at ok ⊢
  split at ok
  · rename_i h
    rw [ite_eq_left h]
    obtain ⟨binding, a, b, z, value, tree⟩ := h
    have hw := (cast_score e p.poly c.witness).symm.trans (congrArg e.cast value)
    rw [hw]
    refine ⟨binding, ?_, rfl, cover_sound e p.poly c.value p.box c.tree tree, classify_sound e _ _ ok⟩
    · exact ⟨⟨e.le a.1, e.le a.2⟩, ⟨e.le b.1, e.le b.2⟩, ⟨e.le z.1, e.le z.2⟩⟩
  · grind

end Spike
