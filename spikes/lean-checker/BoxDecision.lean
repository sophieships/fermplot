import BoxCover

open Std Lean.Grind
namespace Spike.Linear

inductive Exhibit where
  | cover (p : Plan)
  | point (w : Point Rat)
  | straddle (w : Point Rat) (p : Plan)

inductive Answer where
  | accept
  | reject
  | incomplete
  | outside
  | unsupported (w : Point Rat)
  | uncleared (w : Point Rat)
  | unresolved (w : Point Rat)
  deriving DecidableEq

variable {n : Nat}

scoped instance (b : Box) (w : Point Rat) : Decidable (Inside id b w) := by
  unfold Inside id
  infer_instance

def atPoint (m : Model) (l : Threshold) (w : Point Rat) (t : Rat) :=
  clears (margin l.side l.value (dot (features w) m.b)) t
    (m.variance * (1 + leverage m.inv.matrix (features w)))

def inspectBox (b : Box) (m : Model) (l : Threshold) : Exhibit → Answer
  | .cover p =>
    if wellSplit b p then
      if covers m l l.t.hi b p then .accept else .incomplete
    else .reject
  | .point w =>
    if Inside id b w then
      if leverage m.inv.matrix (features w) ≤ m.H then
        if atPoint m l w l.t.lo then .reject else .uncleared w
      else .unsupported w
    else .reject
  | .straddle w p =>
    if Inside id b w ∧ wellSplit b p ∧ ¬atPoint m l w l.t.hi then
      if covers m l l.t.lo b p then .unresolved w else .incomplete
    else .reject

def boxCheck (s : Study n) (m : Model) (ex : Exhibit) : Answer :=
  match s.limit with
  | none => .reject
  | some l =>
    if Proper s.box ∧ 0 ≤ l.t.lo ∧ l.t.lo ≤ l.t.hi ∧ checked s m then
      if spans s then inspectBox s.box m l ex else .outside
    else .reject

variable {R : Type} [CommRing R] [LE R] [LT R] (e : Embedding R)

def BoxClaim (s : Study n) (m : Model) (l : Threshold) (ex : Exhibit) : Answer → Prop
  | .accept => ∀ x, Inside e.cast s.box x → InRanges e s x ∧ Supported e m x ∧
      ∀ t, e.cast l.t.lo ≤ t → t ≤ e.cast l.t.hi → ClearsAt e m l x t
  | .outside => ¬∀ x, Inside e.cast s.box x → InRanges e s x
  | .unsupported w => Inside e.cast s.box (w.map e.cast) ∧ ¬Supported e m (w.map e.cast)
  | .uncleared w =>
    Inside e.cast s.box (w.map e.cast) ∧ InRanges e s (w.map e.cast) ∧
      Supported e m (w.map e.cast) ∧
      ∀ t, e.cast l.t.lo ≤ t → t ≤ e.cast l.t.hi → ¬ClearsAt e m l (w.map e.cast) t
  | .unresolved w =>
    (∀ x, Inside e.cast s.box x → InRanges e s x ∧ Supported e m x ∧ ClearsAt e m l x (e.cast l.t.lo)) ∧
    Inside e.cast s.box (w.map e.cast) ∧ ¬ClearsAt e m l (w.map e.cast) (e.cast l.t.hi)
  | .incomplete =>
    match ex with
    | .cover p => wellSplit s.box p ∧ ¬covers m l l.t.hi s.box p
    | .straddle _ p => wellSplit s.box p ∧ ¬covers m l l.t.lo s.box p
    | .point _ => False
  | .reject => False

def BoxResult (s : Study n) (m : Model) (ex : Exhibit) (out : Answer) : Prop :=
  Proper s.box ∧ FitBox e s m ∧ ∃ l, s.limit = some l ∧
    0 ≤ e.cast l.t.lo ∧ e.cast l.t.lo ≤ e.cast l.t.hi ∧ BoxClaim e s m l ex out

private theorem inside_cast {w : Point Rat} {b : Box} (h : Inside id b w) :
    Inside e.cast b (w.map e.cast) :=
  ⟨⟨e.le h.1.1,e.le h.1.2⟩,⟨e.le h.2.1.1,e.le h.2.1.2⟩,⟨e.le h.2.2.1,e.le h.2.2.2⟩⟩

variable [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

omit [OrderedRing R] in
private theorem point_cast (m : Model) (l : Threshold) (w : Point Rat) (t : Rat) :
    atPoint m l w t ↔ ClearsAt e m l (w.map e.cast) (e.cast t) := by
  simp only [atPoint, cast_clears e l, ClearsAt, e.mul, e.add, e.one,
    cast_dot, cast_leverage, cast_features]

private theorem downward {s : Study n} {m : Model} (fitOk : FitBox e s m)
    (l : Threshold) (x : Point R) {u v : R} (hu : 0 ≤ u) (h : u ≤ v)
    (ok : ClearsAt e m l x v) : ClearsAt e m l x u := by
  have hv := fitOk.2.2.2.2.1
  have lev : 0 ≤ leverage (liftM e.cast m.inv.matrix) (features x) := by
    rw [leverage_identity fitOk.2.1]
    exact (squares _).1
  have pos := OrderedRing.mul_nonneg hv
    (show 0 ≤ 1 + leverage (liftM e.cast m.inv.matrix) (features x) by grind)
  have sq := le_trans (OrderedRing.mul_le_mul_of_nonneg_left h hu)
    (OrderedRing.mul_le_mul_of_nonneg_right h (le_trans hu h))
  exact ⟨ok.1, lt_of_le_of_lt (OrderedRing.mul_le_mul_of_nonneg_right sq pos) ok.2⟩

private theorem inspect_sound (s : Study n) (m : Model) (l : Threshold) (ex : Exhibit)
    (hw : Proper s.box) (fitOk : FitBox e s m) (ranges : spans s) (lo : 0 ≤ e.cast l.t.lo)
    (ok : inspectBox s.box m l ex ≠ .reject) :
    BoxClaim e s m l ex (inspectBox s.box m l ex) := by
  cases ex with
  | cover p =>
    simp only [inspectBox] at ok ⊢
    split
    · rename_i valid
      split
      · rename_i cert
        intro x hx
        have h := covers_sound e m l _ _ _ hw valid cert x hx
        exact ⟨spans_sound e s ranges x hx, h.1, fun _ a b => downward e fitOk l x (le_trans lo a) b h.2⟩
      · rename_i fail
        exact ⟨valid,fail⟩
    · grind
  | point w =>
    have hs : Supported e m (w.map e.cast) ↔ leverage m.inv.matrix (features w) ≤ m.H := by
      rw [Supported, ← cast_features, ← cast_leverage, reflect_le]
    simp only [inspectBox] at ok ⊢
    split
    · rename_i hw'
      have hx := inside_cast e hw'
      split
      · rename_i sup
        split
        · grind
        · rename_i bad
          exact ⟨hx, spans_sound e s ranges _ hx, hs.mpr sup,
            fun _ a _ h => bad ((point_cast e _ _ _ _).mpr (downward e fitOk l _ lo a h))⟩
      · rename_i bad
        exact ⟨hx,fun h => bad (hs.mp h)⟩
    · grind
  | straddle w p =>
    simp only [inspectBox] at ok ⊢
    split
    · rename_i h
      split
      · rename_i cert
        refine ⟨fun x hx => ⟨spans_sound e s ranges x hx, covers_sound e m l _ _ _ hw h.2.1 cert x hx⟩,
          inside_cast e h.1, fun bad => h.2.2 ((point_cast e _ _ _ _).mpr bad)⟩
      · rename_i fail
        exact ⟨h.2.1,fail⟩
    · grind

theorem box_sound (s : Study n) (m : Model) (ex : Exhibit) (ok : boxCheck s m ex ≠ .reject) :
    BoxResult e s m ex (boxCheck s m ex) := by
  simp only [boxCheck] at ok ⊢
  split at ok
  · contradiction
  · rename_i l hl
    split at ok
    · rename_i h
      rw [ite_eq_left h]
      have lo := e.le h.2.1
      rw [e.zero] at lo
      have fitOk := checked_sound e s m h.2.2.2
      refine ⟨h.1,fitOk,l,hl,lo,e.le h.2.2.1,?_⟩
      split at ok
      · rename_i ranges
        rw [ite_eq_left ranges]
        exact inspect_sound e s m l ex h.1 fitOk ranges lo ok
      · rename_i bad
        rw [ite_eq_right bad]
        exact fun all => bad (spans_needed e s h.1 all)
    · contradiction

end Spike.Linear
