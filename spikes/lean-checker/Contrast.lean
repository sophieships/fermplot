import Linear

open Lean.Grind Std
namespace Spike.Linear

variable {n p : Nat} {R : Type} [CommRing R]

def Identified (X : Mat n p R) (q : Vec p R) : Prop :=
  ∀ b c, mv X b = mv X c → dot q b = dot q c

inductive Evidence (n p : Nat) where
  | weights (u : Vec p Rat) (w : Vec n Rat)
  | alias (v : Vec p Rat)

def contrast (X : Mat n p Rat) (q : Vec p Rat) : Evidence n p → Bool
  | .weights u w => decide ((∀ j, mv (tr X) w j = q j) ∧ ∀ i, w i = mv X u i)
  | .alias v => decide ((∀ i, mv X v i = 0) ∧ dot q v ≠ 0)

theorem recover (X : Mat n p R) (q : Vec p R) (w : Vec n R) (h : mv (tr X) w = q) :
    Identified X q ∧ ∀ b, dot q b = dot w (mv X b) := by
  have hw (b) : dot q b = dot w (mv X b) := by rw [adjoint, h]
  exact ⟨fun b c he => by rw [hw b, hw c, he], hw⟩

theorem obstruct (X : Mat n p R) (q v : Vec p R)
    (hv : mv X v = fun _ => 0) (hq : dot q v ≠ 0) :
    ¬Identified X q ∧ ¬∃ w, mv (tr X) w = q := by
  have hn : ¬Identified X q := by
    intro hid
    have hz : mv X (fun _ => 0) = fun _ => 0 := by
      funext i
      exact (dot_comm _ _).trans (dot_zero _)
    apply hq
    rw [hid v _ (hv.trans hz.symm), dot_comm, dot_zero]
  exact ⟨hn, fun ⟨w, hw⟩ => hn (recover X q w hw).1⟩

variable [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

theorem minimum_weights (X : Mat n p R) (q u : Vec p R) (w : Vec n R)
    (hq : mv (tr X) w = q) (hw : w = mv X u) :
    (∀ z, mv (tr X) z = q → dot w w ≤ dot z z ∧ (dot z z = dot w w → z = w)) ∧
    ∀ y b, mv (gram X) b = mv (tr X) y → dot q b = dot w y := by
  constructor
  · intro z hz
    have eq : dot z w = dot w w := by
      calc
        _ = dot z (mv X u) := by rw [hw]
        _ = dot w (mv X u) := by rw [adjoint, adjoint X w, hz, hq]
        _ = _ := by rw [hw]
    have norm : dot (diff z w) (diff z w) = dot z z - dot w w := by
      rw [dot_diff, dot_comm z (diff z w), dot_comm w (diff z w),
        dot_diff, dot_diff, dot_comm w z, eq]
      grind
    have ⟨hn, he⟩ := squares (diff z w)
    refine ⟨by grind, fun h => ?_⟩
    have hv := he (by grind)
    funext i
    have hi := congrFun hv i
    unfold diff at hi
    grind
  · intro y b hb
    rw [← hq, ← adjoint, hw, dot_comm (mv X u), adjoint, ← gram_action, hb,
      dot_comm (mv X u), adjoint]

variable (e : Embedding R)

def ContrastResult (X : Mat n p Rat) (q : Vec p Rat) (ev : Evidence n p) : Prop :=
  let A := liftM e.cast X
  let c := liftV e.cast q
  match ev with
  | .weights _ w =>
    let a := liftV e.cast w
    mv (tr A) a = c ∧ Identified A c ∧ (∀ b, dot c b = dot a (mv A b)) ∧
    (∀ z, mv (tr A) z = c → dot a a ≤ dot z z ∧ (dot z z = dot a a → z = a)) ∧
    ∀ y b, mv (gram A) b = mv (tr A) y → dot c b = dot a y
  | .alias v => mv A (liftV e.cast v) = (fun _ => 0) ∧ dot c (liftV e.cast v) ≠ 0 ∧
    ¬Identified A c ∧ ¬∃ w, mv (tr A) w = c

theorem contrast_sound (X : Mat n p Rat) (q : Vec p Rat) (ev : Evidence n p)
    (ok : contrast X q ev) : ContrastResult e X q ev := by
  cases ev with
  | weights u w =>
    simp only [contrast, decide_eq_true_eq] at ok
    have h := cast_mv e (tr X) w
    rw [funext ok.1] at h
    have hw := cast_mv e X u
    rw [← show w = mv X u from funext ok.2] at hw
    have recovers := recover _ _ _ h.symm
    exact ⟨h.symm, recovers.1, recovers.2, minimum_weights _ _ _ _ h.symm hw⟩
  | alias v =>
    simp only [contrast, decide_eq_true_eq] at ok
    have hv := (cast_mv e X v).symm
    rw [show mv X v = fun _ => 0 from funext ok.1] at hv
    have hz : liftV e.cast (fun _ : Fin n => 0) = fun _ => 0 := funext fun _ => e.zero
    have hq : dot (liftV e.cast q) (liftV e.cast v) ≠ 0 := by
      rw [← cast_dot, ← e.zero]
      rcases lt_trichotomy (dot q v) 0 with h | h | h
      · exact ne_of_lt (e.lt h)
      · exact False.elim (ok.2 h)
      · exact Ne.symm (ne_of_lt (e.lt h))
    exact ⟨hv.trans hz, hq, obstruct _ _ _ (hv.trans hz) hq⟩

end Spike.Linear
