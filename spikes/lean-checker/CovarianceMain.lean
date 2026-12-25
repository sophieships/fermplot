import Covariance
import StudyInput

open Std Lean.Grind
namespace Spike.Linear

/-- The largest relative error a check may accept. No input can change it. -/
def covarianceLimit : Rat := 1 / 10^8

structure CovarianceRequest where
  n : Nat
  p : Nat
  X : Mat n p Rat
  U : Mat p p Rat
  claim : Rat

/-- Reads `covariance-check-v1 n p`, the rows of `X`, the rows of `U` and the claimed error.
Any further token, such as a limit or an expected answer, makes the input malformed. -/
def covarianceRequest : Read CovarianceRequest := do
  guard ((← word) = "covariance-check-v1")
  let n ← count
  let p ← count
  return ⟨n, p, ← vec n (vec p rat), ← vec p (vec p rat), ← rat⟩

/-- Each answer about a well-formed input carries the exact error `‖Uᵀ(XᵀX)U − I‖∞`. -/
inductive CovarianceAnswer where
  | verified (error : Rat)
  | understated (error : Rat)
  | overCap (error : Rat)
  | malformed

def judgeCovariance (r : CovarianceRequest) : CovarianceAnswer :=
  let error := covarianceError r.X r.U
  if r.claim < error then .understated error
  else if covarianceLimit < r.claim then .overCap error
  else .verified error

def checkCovariance (raw : String) : CovarianceAnswer :=
  match parse covarianceRequest (tokens raw) with
  | some r => judgeCovariance r
  | none => .malformed

def CovarianceAnswer.word : CovarianceAnswer → String
  | .verified _ => "verified"
  | .understated _ => "understated"
  | .overCap _ => "over-cap"
  | .malformed => "malformed"

def CovarianceAnswer.line (a : CovarianceAnswer) : String :=
  match a with
  | .verified error | .understated error | .overCap error => s!"{a.word} {error}"
  | .malformed => a.word

/-- Exit status 1 is left to Lean, which uses it when the program itself fails. -/
def CovarianceAnswer.code : CovarianceAnswer → UInt32
  | .verified _ => 0
  | .understated _ => 2
  | .overCap _ => 3
  | .malformed => 4

/-- What each answer says about the request that was parsed. -/
def CovarianceAnswer.Means (a : CovarianceAnswer) (raw : String) : Prop :=
  let about (error : Rat) (claim : CovarianceRequest → Prop) := ∃ r,
    parse covarianceRequest (tokens raw) = some r ∧ error = rowNorm (defect r.X r.U) ∧ claim r
  match a with
  | .verified error => about error fun r => error ≤ r.claim ∧ r.claim ≤ covarianceLimit
  | .understated error => about error fun r => r.claim < error
  | .overCap error => about error fun r => error ≤ r.claim ∧ covarianceLimit < r.claim
  | .malformed => parse covarianceRequest (tokens raw) = none

theorem checkCovariance_means (raw : String) : (checkCovariance raw).Means raw := by
  unfold checkCovariance
  split
  · rename_i r h
    have same := covarianceError_eq r.X r.U
    simp only [judgeCovariance]
    split
    · exact ⟨r, h, same, by assumption⟩
    · split
      · exact ⟨r, h, same, Rat.not_lt.mp (by assumption), by assumption⟩
      · exact ⟨r, h, same, Rat.not_lt.mp (by assumption), Rat.not_lt.mp (by assumption)⟩
  · assumption

theorem verified_iff (a : CovarianceAnswer) :
    (a.word = "verified" ↔ ∃ error, a = .verified error) ∧
    (a.code = 0 ↔ ∃ error, a = .verified error) := by
  cases a <;> simp [CovarianceAnswer.word, CovarianceAnswer.code]

section
variable {R : Type} [CommRing R] [LE R] [LT R] (e : Embedding R)

/-- The design has an exact inverse `B = (XᵀX)⁻¹`. For every such `B`, the stored leverage of each
row is within a factor `1 ± k` of the exact one, and each covariance is within `k √(h(u) h(v))`. -/
def CovarianceBounds {n p : Nat} (X : Mat n p Rat) (U : Mat p p Rat) (k : Rat) : Prop :=
  (∃ B : Mat p p Rat, RightInverse (liftM e.cast X) (liftM e.cast B)) ∧
  ∀ B : Mat p p R, RightInverse (liftM e.cast X) B →
    (∀ q, (1 - e.cast k) * leverage B q ≤ factorCovariance (liftM e.cast U) q q ∧
      factorCovariance (liftM e.cast U) q q ≤ (1 + e.cast k) * leverage B q) ∧
    ∀ u v, let M := factorCovariance (liftM e.cast U) u v - covariance B u v
      M*M ≤ e.cast k * e.cast k * (leverage B u * leverage B v)

variable [IsLinearOrder R] [LawfulOrderLT R] [OrderedRing R]

theorem bounds_of_check {n p : Nat} {X : Mat n p Rat} {U : Mat p p Rat} {k : Rat}
    (ok : covarianceCheck X U k) : CovarianceBounds e X U k :=
  ⟨covarianceCheck_inverse e X U k ok, fun _ => covarianceCheck_sound e X U k ok⟩

/-- **What `verified` proves.** The input parsed, the claim covers the exact error and is at most
`1/10⁸`, and both the printed error and the claim bound every variance and covariance. -/
theorem checkCovariance_sound (raw : String) (ok : (checkCovariance raw).word = "verified") :
    ∃ r error, parse covarianceRequest (tokens raw) = some r ∧
      checkCovariance raw = .verified error ∧ error = rowNorm (defect r.X r.U) ∧
      error ≤ r.claim ∧ r.claim ≤ 1 / 10^8 ∧
      CovarianceBounds e r.X r.U error ∧ CovarianceBounds e r.X r.U r.claim := by
  obtain ⟨error, answer⟩ := (verified_iff _).1.mp ok
  have means := checkCovariance_means raw
  rw [answer] at means
  obtain ⟨r, parsed, same, covers, small⟩ := means
  have below : r.claim < 1 := Std.lt_of_le_of_lt small (by decide +kernel)
  have check (k : Rat) (hk : error ≤ k) (lt : k < 1) : covarianceCheck r.X r.U k :=
    (covarianceCheck_iff _ _ _).mpr ⟨same ▸ hk, lt⟩
  exact ⟨r, error, parsed, answer, same, covers, small,
    bounds_of_check e (check _ Rat.le_refl (Std.lt_of_le_of_lt covers below)),
    bounds_of_check e (check _ covers below)⟩

end
end Spike.Linear

/-- Prints one line for each file. The exit status is 0 only when every file is verified, and is
otherwise the largest status among the files. -/
def main (args : List String) : IO UInt32 := do
  if args.isEmpty then throw (IO.userError "expected covariance check files")
  let mut code := 0
  for path in args do
    let answer := Spike.Linear.checkCovariance (← IO.FS.readFile path)
    IO.println answer.line
    code := max code answer.code
  return code
