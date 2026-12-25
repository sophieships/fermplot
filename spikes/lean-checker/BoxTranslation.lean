import BoxDecision

open Std Lean.Grind
namespace Spike.Linear

variable {n : Nat}

def intercept (c : Rat) : Vec 10 Rat := fun i => unit 0 i * c

def shiftLimit (c : Rat) (l : Threshold) := {l with value := l.value - c}

def shiftModel (c : Rat) (m : Model) := {m with b := diff m.b (intercept c)}

def shiftStudy (c : Rat) (s : Study n) : Study n :=
  {s with y := fun i => s.y i - c, limit := s.limit.map (shiftLimit c)}

private theorem offset (x : Point Rat) (c : Rat) : dot (features x) (intercept c) = c := by
  unfold intercept
  rw [dot_scale, dot_comm, dot_unit]
  exact Rat.one_mul c

private theorem shifted (b : Vec 10 Rat) (x : Point Rat) (c : Rat) :
    dot (features x) (diff b (intercept c)) = dot (features x) b - c := by
  rw [dot_comm, dot_diff, dot_comm b, dot_comm (intercept c), offset]

private theorem cancel (a b c : Rat) (s : Side) : margin s (a-c) (b-c) = margin s a b := by
  cases s <;> simp only [margin] <;> grind

private theorem tests_shift (m : Model) (l : Threshold) (t c : Rat) (w : Box) :
    tests (shiftModel c m) (shiftLimit c l) t w = tests m l t w := by
  have eq (kind : FieldKind) :
      field (diff m.b (intercept c)) m.inv.matrix l.side (l.value-c) t m.variance m.H kind =
      field m.b m.inv.matrix l.side l.value t m.variance m.H kind := by
    funext x
    cases kind <;> simp only [field, shifted, cancel]
  simp only [tests_eq, shiftModel, shiftLimit, eq]

private theorem covers_shift (m : Model) (l : Threshold) (t c : Rat) (w : Box) (p : Plan) :
    covers (shiftModel c m) (shiftLimit c l) t w p = covers m l t w p := by
  induction p generalizing w with
  | leaf => exact tests_shift m l t c w
  | split _ _ _ _ ih jh => simp only [covers, ih, jh]

private theorem inspect_shift (m : Model) (l : Threshold) (c : Rat) (w : Box) (ex : Exhibit) :
    inspectBox w (shiftModel c m) (shiftLimit c l) ex = inspectBox w m l ex := by
  have point (x : Point Rat) (t : Rat) :
      atPoint (shiftModel c m) (shiftLimit c l) x t = atPoint m l x t := by
    simp only [atPoint, shiftModel, shiftLimit, shifted, cancel]
  have ht : (shiftLimit c l).t = l.t := rfl
  have hi : (shiftModel c m).inv = m.inv := rfl
  have hh : (shiftModel c m).H = m.H := rfl
  cases ex <;> simp only [inspectBox, point, ht, hi, hh, covers_shift]

theorem box_translated (s : Study n) (m : Model) (ex : Exhibit) (c : Rat)
    (inv : RightInverse (design s.points) m.inv.matrix) :
    boxCheck (shiftStudy c s) (shiftModel c m) ex = boxCheck s m ex := by
  have rows : (shiftStudy c s).y = diff s.y (mv (design s.points) (intercept c)) := by
    funext i
    simp only [shiftStudy, diff, mv, design, offset]
  have hp : (shiftStudy c s).points = s.points := rfl
  have same : checked (shiftStudy c s) (shiftModel c m) = checked s m := by
    apply Bool.eq_iff_iff.mpr
    have sub (a b t : Rat) : a-t = b-t ↔ a = b := by grind
    unfold checked
    simp only [decide_eq_true_eq]
    simp only [hp, rows, shiftModel, (translated inv s.y (intercept c)).1,
      rss, mv_diff]
    simp (config := {unfoldPartialApp := true}) only [diff, sub, show ∀ a b t : Rat, a-t-(b-t) = a-b by intros; grind]
  have hw : (shiftStudy c s).box = s.box := rfl
  have hs : spans (shiftStudy c s) = spans s := rfl
  have hl : (shiftStudy c s).limit = s.limit.map (shiftLimit c) := rfl
  have ht (l : Threshold) : (shiftLimit c l).t = l.t := rfl
  cases h : s.limit <;> simp only [boxCheck, hl, h, Option.map, hw, hs, same, ht, inspect_shift]

end Spike.Linear
