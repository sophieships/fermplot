import Lean
import RowOrder

open Lean.Grind Std Spike Spike.Linear

/-! The rows `(1,0)`, `(1,1)`, `(1,3)` have leverages 10/14, 5/14 and 13/14, and `(x, y)` has
`(10x² − 8xy + 3y²)/14`. -/

private def pair (a b : Rat) : Vec 2 Rat := fun j => if j = 0 then a else b
private def line (a b c : Rat) : Mat 3 2 Rat := fun i => pair 1 #v[a,b,c][i]
private def rows := line 0 1 3
private def inverse : Inverse 2 := ⟨14, fun i j => #v[#v[10,-4], #v[-4,3]][i][j]⟩

private def maps : List (Vector (Fin 3) 3) :=
  (List.finRange 3).flatMap fun a => (List.finRange 3).flatMap fun b =>
    (List.finRange 3).map fun c => #v[a,b,c]
private def distinct (σ : Vector (Fin 3) 3) : Bool := decide (∀ i j : Fin 3, σ[i] = σ[j] → i = j)
private def orders := maps.filter distinct
private def pick (X : Mat 3 2 Rat) (σ : Vector (Fin 3) 3) : Mat 3 2 Rat := fun i => X σ[i]
#guard maps.length = 27 ∧ orders.length = 6

-- Of all 27 row maps, the certificate accepts exactly the six that repeat no row.
#guard maps.all fun σ => gramCheck (pick rows σ) inverse == distinct σ

-- Only the row `(1,3)` covers the first box, whose bound is 10.83/14. The second has bound 14.75/14.
private def box (X : Mat 3 2 Rat) (D : Inverse 2) (r : Rat) : Bool :=
  rowBoxWithin X D (pair 1 1) (pair 0 r) 0
#guard rowBoxBound inverse.matrix (pair 1 1) (pair 0 (11/10)) = 1083/1400
#guard orders.all fun σ => box (pick rows σ) inverse (11/10) && !box (pick rows σ) inverse (3/2)

-- Two rounded factors of the inverse: the second pivots the columns in the other order.
private def fine : Mat 2 2 Rat := fun i j => #v[#v[577,-617], #v[0,463]][i][j] / 1000
private def coarse : Mat 2 2 Rat := fun i j => #v[#v[0,85], #v[32,-34]][i][j] / 100
private def exactly (X : Mat 3 2 Rat) (U : Mat 2 2 Rat) (k : Rat) (q : Vec 2 Rat) : Support :=
  support X U k 0 (.exact X U q)
private def queries : List (Vec 2 Rat) := [pair 1 3, pair 1 4, pair 1 (-7/20)]

-- With the factor fixed, each of the three outcomes holds in every order.
#guard orders.all fun σ =>
  queries.map (exactly (pick rows σ) coarse (1/20)) = [.within, .beyond, .unresolved]
-- With another factor a query can become undecided, so equality for every factor would be false.
#guard orders.all fun σ =>
  queries.map (exactly (pick rows σ) fine (1/500)) = [.within, .beyond, .beyond]
-- The cross enclosures have to move with their rows.
#guard (support (pick rows #v[2,1,0]) fine (1/500) 0 (.exact rows fine (pair 1 3))) = .unresolved

-- An altered row is not a reordering: the certificate and the box test refuse it in every position.
#guard orders.all fun σ => (List.finRange 3).all fun i =>
  let altered : Mat 3 2 Rat := fun a => if a = i then pair 1 2 else pick rows σ a
  !gramCheck altered inverse && !box altered inverse (11/10)
-- With its own certificate, `(1,2)` in place of `(1,3)` changes the decision for the row `(1,3)`.
private def shorter : Inverse 2 := ⟨6, fun i j => #v[#v[5,-3], #v[-3,3]][i][j]⟩
#guard gramCheck (line 0 1 2) shorter
#guard rowBoxWithin rows inverse (pair 1 3) (pair 0 0) 0
#guard !rowBoxWithin (line 0 1 2) shorter (pair 1 3) (pair 0 0) 0
-- A change of 1/100 passes the same factor and error bound, and reverses the support decision.
private def moved := line 0 1 (301/100)
#guard covarianceCheck rows fine (1/50) && covarianceCheck moved fine (1/50)
#guard orders.all fun σ =>
  exactly (pick rows σ) fine (1/50) (pair 1 (301/100)) = .beyond &&
  exactly (pick moved σ) fine (1/50) (pair 1 (301/100)) = .within

section Uses
variable {n p : Nat}

/-- Reversing any number of rows. -/
example (X : Mat n p Rat) (D : Inverse p) (U : Mat p p Rat) (c r q : Vec p Rat) (k s : Rat) :
    gramCheck (fun i => X i.rev) D = gramCheck X D ∧
    rowBoxWithin (fun i => X i.rev) D c r s = rowBoxWithin X D c r s ∧
    support (fun i => X i.rev) U k s (.exact (fun i => X i.rev) U q) =
      support X U k s (.exact X U q) :=
  have h : Function.Injective (Fin.rev : Fin n → Fin n) := fun _ _ => Fin.rev_inj.mp
  ⟨gramCheck_reorder h X D, rowBoxWithin_reorder h X D c r s, support_exact_reorder h X U k s q⟩

/-- Both factors decide this query, so the agreement theorem applies to it. -/
example : exactly (fun i => rows i.rev) coarse (1/20) (pair 1 4) = exactly rows fine (1/500) (pair 1 4) :=
  support_reorder_agree (fun _ _ => Fin.rev_inj.mp) rationals rows fine coarse _ _ _ _ _ _
    (RowQuery.exact_holds rationals ..) (RowQuery.exact_holds rationals ..)
    (by decide +kernel) (by decide +kernel)

end Uses

#print axioms rowBoxWithin_reorder
#print axioms support_reorder_agree

open Lean in
run_elab do
  for decl in [``reorder_onto, ``dot_reorder, ``gram_reorder, ``rightInverse_reorder,
      ``gramCheck_reorder, ``rowBoxWithin_reorder, ``covarianceCheck_reorder, ``support_reorder,
      ``support_exact_reorder, ``maxLeverage_reorder, ``support_reorder_agree] do
    for ax in ← collectAxioms decl do
      unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{decl} depends on unexpected axiom {ax}"
