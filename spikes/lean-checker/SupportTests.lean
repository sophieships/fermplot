import Lean
import SupportMain

open Lean.Grind Std Spike Spike.Linear

private def answer (body : String) : String := supportLine (checkSupport ("support-check-v1 " ++ body))

-- One coefficient, one row and the exact factor: the leverage is `q²` and the region is `q² ≤ 1 + s`.
#guard ["1", "-1", "0", "1/2", "-999/1000"].all fun q => answer ("1 1 1 1 0 0 " ++ q) = "within"
#guard ["2", "-2", "1001/1000"].all fun q => answer ("1 1 1 1 0 0 " ++ q) = "beyond"
-- The boundary belongs to the region, and a step of 1/10³⁰ in the query or the slack leaves it.
#guard answer "1 1 1 1 0 3 2" = "within"
#guard answer "1 1 1 1 0 3 2000000000000000000000000000001/1000000000000000000000000000000" = "beyond"
#guard answer "1 1 1 1 0 2999999999999999999999999999999/1000000000000000000000000000000 2" = "beyond"
-- The query is compared with the largest training leverage, wherever that row is.
#guard ["3 4", "4 3"].all fun X =>
  answer s!"2 1 {X} 1/5 0 0 4" = "within" && answer s!"2 1 {X} 1/5 0 0 5" = "beyond"

-- X = (1, 1/10000) and U = 1 put the factor error exactly on the limit of 1/10⁸.
#guard answer "2 1 1 1/10000 1 1/100000000 0 1" = "within"
#guard answer "2 1 1 1/10000 1 1/100000000 0 1/10000" = "within"
#guard answer "2 1 1 1/10000 1 1/100000000 0 2" = "beyond"
-- A claim below the error or above the limit decides nothing, even for a row that is plainly decidable.
#guard ["1", "2"].all fun q =>
  answer ("2 1 1 1/10000 1 99999999/10000000000000000 0 " ++ q) = "unresolved" &&
  answer ("2 1 1 1/10000 1 100000001/10000000000000000 0 " ++ q) = "unresolved" &&
  ["1/2", "1", "1000", "-1", "-1/100000000", "100000001/10000000000000000"].all fun claim =>
    answer s!"1 1 1 1 {claim} 0 {q}" = "unresolved"
#guard answer "1 1 1 0 1 0 0" = "unresolved"
#guard answer "2 2 1 1 1 1 1 0 0 1 1/100000000 0 1 1" = "unresolved"

-- A two-level factorial with interaction: every tested row has leverage one, and the query
-- `(1, a, 1, a)` has leverage `(1 + a²)/2`.
private def corners : List String := ["1 -1 -1 1", "1 1 -1 -1", "1 -1 1 -1", "1 1 1 1"]
private def factorial (u claim slack q : String) : String :=
  s!"4 4 {" ".intercalate corners} {u} 0 0 0 0 {u} 0 0 0 0 {u} 0 0 0 0 {u} {claim} {slack} {q}"

#guard answer (factorial "1/2" "0" "21/200" "1 11/10 1 11/10") = "within"
#guard answer (factorial "1/2" "0" "104999999999/1000000000000" "1 11/10 1 11/10") = "beyond"

-- A factor with relative error about 8/10⁹ and the claim 1/10⁸.
private def inexact := factorial "500000001/1000000000" "1/100000000"
#guard corners.all fun q => ["0", "1/1000000000"].all fun s => answer (inexact s q) = "within"
#guard answer (inexact "0" "1 0 0 0") = "within"
#guard answer (inexact "1/1000000000" "1 1000000000001/1000000000000 1 1000000000001/1000000000000") = "within"
#guard answer (inexact "0" "1 1000000000001/1000000000000 1 1000000000001/1000000000000") = "unresolved"
#guard answer (inexact "1/1000000000" "1 100000001/100000000 1 100000001/100000000") = "unresolved"
#guard answer (inexact "1/1000000000" "1 1000001/1000000 1 1000001/1000000") = "beyond"

-- Changing any one entry of X or U breaks the zero claim, so neither can be taken on trust.
private def judge (ts : List String) : String := supportLine (checkSupport (" ".intercalate ts))
private def sound : List String := tokens ("support-check-v1 " ++ factorial "1/2" "0" "0" "1 1 1 1")
#guard sound.length = 41 && judge sound = "within"
#guard (List.range 32).all fun i => judge (sound.set (i+3) "7") = "unresolved"

-- An answer, limit or number supplied anywhere in the input is malformed, and so is a missing token.
#guard (List.range 42).all fun i => ["within", "beyond", "unresolved", "malformed", "accept"].all fun w =>
  judge (sound.insertIdx i w) = "malformed"
#guard ["0", "1", "1/100000000", "within", "support-check-v1"].all fun w => judge (sound ++ [w]) = "malformed"
#guard (List.range 41).all fun i => judge (sound.eraseIdx i) = "malformed"
#guard judge (sound ++ sound) = "malformed"

#guard ["", "1", "1 1", "0 1 1 0 0 1", "1 0 1 0 0", "0 0 0 0", "-1 1 1 1 0 0 1", "1/1 1 1 1 0 0 1",
  "99999999999 1 1 1 0 0 1", "1 99999999999 1 1 0 0 1", "2 1 1 1 0 0 1", "1 2 1 1 0 0 1",
  "1 1 1 1 0 -1 1", "1 1 1 1 0 -1/1000000000000000000000000000000 1", "1 1 1 1 0 0",
  "1 1 1 1 0 0 1 1", "1 1 1/0 1 0 0 1", "1 1 1 1/0 0 0 1", "1 1 1 1 1/0 0 1", "1 1 1 1 0 1/0 1",
  "1 1 1 1 0 0 1/0", "1 1 1 1 0 0 1/-2", "1 1 1 1 0 0 1/2/3", "1 1 1 1 0 0 0.5", "1 1 1 1 1e-9 0 1",
  "1 1 1 1 0 0 nan", "1 1 inf 1 0 0 1", "1 1 1 1 0 0 1,", "1 1 1 1 0 0 within"].all fun body =>
    answer body = "malformed"
#guard ["", " \n", "support-check-v1", "1 1 1 1 0 0 1", "support-check-v2 1 1 1 1 0 0 1",
  "Support-check-v1 1 1 1 1 0 0 1", "covariance-check-v1 1 1 1 1 0 0 1",
  "support-check-v11 1 1 1 0 0 1"].all fun raw => supportLine (checkSupport raw) = "malformed"
#guard supportLine (checkSupport "\n support-check-v1\t1 1\r\n\r\n1  1\n0 0 1\n") = "within"

-- Well-formed files exit 0 whatever they decide, and one malformed file anywhere gives 2.
#guard supportStatus [some .within, some .beyond, some .unresolved] = 0
#guard [[none], [none, some .within], [some .within, none], [some .beyond, none, some .unresolved]].all
  (supportStatus · = 2)

run_elab do
  let (out, code) ← IO.FS.withIsolatedStreams (m := IO) (main ["/dev/null", "/dev/null"])
  unless out = "malformed\nmalformed\n" && code = 2 do throwError "empty files gave {repr out} and {code}"
  let refused ← try discard (main [] : IO UInt32); pure false catch _ => pure true
  unless refused do throwError "no arguments were accepted"

/-- `Compares` speaks about one number: the largest training leverage is unique. -/
example {R : Type} [CommRing R] [LE R] [LT R] [IsLinearOrder R] (e : Embedding R) {n p : Nat}
    {X : Mat n p Rat} {B : Mat p p R} {a b : R} (ha : IsMaxLeverage e X B a) (hb : IsMaxLeverage e X B b) :
    a = b := by
  obtain ⟨⟨i, rfl⟩, above⟩ := ha
  obtain ⟨⟨j, rfl⟩, over⟩ := hb
  exact le_antisymm (over i) (above j)

/-- Over the rationals, `beyond` puts the query strictly above every training row. -/
example (raw : String) (line : supportLine (checkSupport raw) = "beyond") :
    ∃ r, parse supportRequest (tokens raw) = some r ∧ ∃ B : Mat r.p r.p Rat, RightInverse r.X B ∧
      ∀ i, (1 + r.slack) * leverage B (r.X i) < leverage B r.q := by
  obtain ⟨r, parsed, _, _, ⟨B, inv⟩, all⟩ := (checkSupport_sound rationals raw).2 line
  obtain ⟨m, ⟨_, top⟩, less⟩ := all B inv
  refine ⟨r, parsed, B, inv, fun i => ?_⟩
  have := OrderedRing.mul_nonneg (show 0 ≤ 1 + r.slack by have := r.nonneg; grind)
    (show 0 ≤ m - leverage B (r.X i) by have : leverage B (r.X i) ≤ m := top i; grind)
  change (1 + r.slack) * m < leverage B r.q at less
  grind

/-- Over the rationals, `within` names a training row that covers the query. -/
example (raw : String) (line : supportLine (checkSupport raw) = "within") :
    ∃ r, parse supportRequest (tokens raw) = some r ∧ ∃ B : Mat r.p r.p Rat, RightInverse r.X B ∧
      ∃ i, leverage B r.q ≤ (1 + r.slack) * leverage B (r.X i) := by
  obtain ⟨r, parsed, _, _, ⟨B, inv⟩, all⟩ := (checkSupport_sound rationals raw).1 line
  obtain ⟨_, ⟨⟨i, rfl⟩, _⟩, le⟩ := all B inv
  exact ⟨r, parsed, B, inv, i, le⟩

#print axioms checkSupport_sound
#print axioms checkSupport_tested

open Lean in
run_elab do
  for decl in [``checkSupport_sound, ``checkSupport_tested, ``supportRequest_no_extra,
      ``supportRequest_rows, ``supportLine_iff, ``supportStatus_iff, ``malformed_iff,
      ``maxLeverage_isMax, ``main] do
    for ax in ← collectAxioms decl do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{decl} depends on unexpected axiom {ax}"
