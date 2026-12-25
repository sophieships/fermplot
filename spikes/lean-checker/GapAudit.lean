import Lean
import SupportGap

open Std Lean.Grind Spike Spike.Linear

private def rows : Vector (Vector Rat 4) 15 := #v[
  #v[-1, -3/4, 0, 115/16], #v[-1, 0, -1, 53/8], #v[-1, 0, 1, 55/8], #v[-1, 1, 0, 27/4],
  #v[0, -1, -1, 63/8], #v[0, -1, 1, 61/8], #v[0, 1, -1, 63/8], #v[0, 1, 1, 61/8],
  #v[1, -1, 0, 35/4], #v[1, 0, -1, 69/8], #v[1, 0, 1, 71/8], #v[1, 3/4, 0, 147/16],
  #v[1, 0, 0, 39/4], #v[-1, 0, 0, 31/4], #v[0, 0, 0, 39/4]]

private def tenth : Interval := ⟨-1/10, 1/10⟩

-- The support gap does not depend on the response limit.
private def skew : Study 15 :=
  ⟨"r1", ⟨"coded", "coded", "coded"⟩, "g/L", ⟨tenth, tenth, tenth⟩, none,
    fun i => ⟨rows[i][0], rows[i][1], rows[i][2]⟩, fun i => rows[i][3]⟩

private def inverse : Vector (Vector Int 10) 10 := #v[
  #v[1841456, 0, 0, 0, -278888, 0, 0, -1256984, -1006496, -709716],
  #v[0, 235068, 16496, 0, 0, 0, 0, 0, 0, 0],
  #v[0, 16496, 329920, 0, 0, 0, 0, 0, 0, 0],
  #v[0, 0, 0, 292804, 0, 0, 0, 0, 0, 0],
  #v[-278888, 0, 0, 0, 869892, 0, 0, 213852, 353296, -4686],
  #v[0, 0, 0, 0, 0, 585608, 0, 0, 0, 0],
  #v[0, 0, 0, 0, 0, 0, 585608, 0, 0, 0],
  #v[-1256984, 0, 0, 0, 213852, 0, 0, 1161844, 619120, 366502],
  #v[-1006496, 0, 0, 0, 353296, 0, 0, 619120, 1122368, 135752],
  #v[-709716, 0, 0, 0, -4686, 0, 0, 366502, 135752, 751393]]

private def fitted : Model :=
  ⟨⟨2342432, fun i j => inverse[i][j]⟩, #v[39/4, 1, 0, 0, 0, 0, 0, -1, -1, -1].get, 1/40, 1621/2062⟩

theorem skew_accepted : gapCheck skew fitted (33/100) := by decide +kernel

-- The Bernstein support test cannot absorb a nonzero xy term at a corner touching the origin.
theorem skew_mixed_term :
    (gapPoly fitted.inv.matrix fitted.H).ab = 32799/146402 := by decide +kernel

/-- The worked inequality for the fit to `skew`, over any ordered ring containing the rationals. -/
theorem skewed_edge {R : Type} [CommRing R] [LE R] [LT R] [IsLinearOrder R] [LawfulOrderLT R]
    [OrderedRing R] (e : Embedding R) :
    let X := liftM e.cast (design skew.points)
    let B := liftM e.cast fitted.inv.matrix
    RightInverse X B ∧ (∃ i, e.cast (1621/2062) = leverage B (X i)) ∧
      (∀ i, leverage B (X i) ≤ e.cast (1621/2062)) ∧
      ∀ x, Inside e.cast ⟨⟨-1/10, 1/10⟩, ⟨-1/10, 1/10⟩, ⟨-1/10, 1/10⟩⟩ x →
        e.cast (33/100) * (x.a*x.a + x.b*x.b + x.c*x.c) ≤
          e.cast (1621/2062) - leverage B (features x) := by
  obtain ⟨_, _, ⟨_, inv, _, _, _, _, attained, maximal⟩, gap⟩ := gap_sound e _ _ _ skew_accepted
  exact ⟨inv, attained, maximal, fun x hx => (gap x hx).2.2⟩

-- 12/25 is below the z² coefficient. Only the quartic term makes it false.
theorem invalid_bounds : ∀ k ∈ [(1/2 : Rat), 12/25],
    let w : Point Rat := ⟨0, 0, 1/10⟩
    gapBound fitted.inv.matrix fitted.H skew.box k = false ∧ Inside id skew.box w ∧
      fitted.H - leverage fitted.inv.matrix (features w) < k * normSq w := by
  decide +kernel

private def same (s t : Study 15) (m k : Model) : Bool :=
  s.box = t.box && List.ofFn s.points = List.ofFn t.points && List.ofFn s.y = List.ofFn t.y &&
    m.inv.d = k.inv.d && (∀ i j, m.inv.C i j = k.inv.C i j) && List.ofFn m.b = List.ofFn k.b &&
    m.variance = k.variance && m.H = k.H

#eval show IO Unit from do
  match submitted gapProof (← IO.FS.readFile "examples/skew") (← IO.FS.readFile "examples/gap") with
  | some (⟨15, s⟩, m, k) =>
    unless same s skew m fitted && k = 33/100 do throw (IO.userError "example differs from the audited case")
  | _ => throw (IO.userError "example did not decode")

#print axioms gapBound_sound
#print axioms gap_sound
#print axioms verifyGap_sound
#print axioms skew_accepted
#print axioms skew_mixed_term
#print axioms skewed_edge
#print axioms invalid_bounds

open Lean in
run_elab do
  for thm in [``verifyBox_sound, ``gapBound_sound, ``gap_sound, ``verifyGap_sound, ``skew_accepted,
              ``skew_mixed_term, ``skewed_edge, ``invalid_bounds] do
    for ax in ← collectAxioms thm do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{thm} depends on unexpected axiom {ax}"
