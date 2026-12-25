import Lean
import Main
open Spike

#print axioms leaf_sound
#print axioms children
#print axioms cover_sound
#print axioms sqrt_free
#print axioms classify_sound
#print axioms sound
#print axioms verify_sound

private def fixture : Problem :=
  ⟨"r1", ⟨"coded", "coded", "coded"⟩, "g/L", ⟨39/4, 1, 0, 0, 0, 0, 0, -1, -1, -1⟩,
    ⟨⟨-1, 1⟩, ⟨-1, 1⟩, ⟨-1, 1⟩⟩, none⟩

private def clean : Certificate :=
  ⟨fixture, ⟨1/2, 0, 0⟩, 10, .split .a 0 (.leaf ⟨0, 0, 0⟩ (39/4)) (.leaf ⟨1/2, 0, 0⟩ 10)⟩

private def midpoint : Certificate :=
  ⟨fixture, ⟨0, 0, 0⟩, 39/4, .leaf ⟨0, 0, 0⟩ (39/4)⟩

private def limited (h : Interval) : Verdict :=
  let p := { fixture with limit := some ⟨.upper, 12, 1, 1, h⟩ }
  check p { clean with request := p }

theorem marginAccepted : limited ⟨0, 2⟩ = .accept := by decide +kernel
theorem straddling : limited ⟨2, 4⟩ = .unresolved := by decide +kernel
theorem accepted : check fixture clean = .accept := by decide +kernel
theorem rejected : check fixture midpoint = .reject := by decide +kernel
theorem maximum (x : Point Rat) (hx : Inside id fixture.box x) : score fixture.poly id x ≤ 10 :=
  (sound rationals fixture clean (by rw [accepted]; decide)).2.2.2.1 x hx

#print axioms accepted
#print axioms rejected
#print axioms marginAccepted
#print axioms straddling
#print axioms maximum

open Lean in
run_elab do
  for thm in [``verify_sound, ``sqrt_free, ``maximum, ``accepted, ``rejected, ``marginAccepted, ``straddling] do
    for ax in ← collectAxioms thm do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{thm} depends on unexpected axiom {ax}"
