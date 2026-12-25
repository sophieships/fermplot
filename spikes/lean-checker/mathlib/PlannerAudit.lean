import Rounding

/-! Axiom audit, public statements and agreement with recorded Python outputs. -/

open Matrix Planner

#guard dFraction (!![1, 0; 1, -3; 1, 2] : Matrix (Fin 3) (Fin 2) Int) (!![1, 0] : Matrix (Fin 1) (Fin 2) Int) (!![1, -3; 1, -2; 1, 2; 1, 2] : Matrix (Fin 4) (Fin 2) Int) 2 = some (76/81 : Rat)
#guard Planner.adjugate ((!![1, 0; 1, -3; 1, 2] : Matrix (Fin 3) (Fin 2) Int)ᵀ * !![1, 0; 1, -3; 1, 2]) = some (!![13, 1; 1, 3], 38)
#guard dFraction (!![1, -3, 3; 1, -3, -1; 1, 2, -1; 1, 0, 1] : Matrix (Fin 4) (Fin 3) Int) (!![1, -3, 3] : Matrix (Fin 1) (Fin 3) Int) (!![1, 0, 1; 1, 2, -1; 1, -3, -1; 1, 2, -1] : Matrix (Fin 4) (Fin 3) Int) 3 = some (243/310 : Rat)
#guard Planner.adjugate ((!![1, -3, 3; 1, -3, -1; 1, 2, -1; 1, 0, 1] : Matrix (Fin 4) (Fin 3) Int)ᵀ * !![1, -3, 3; 1, -3, -1; 1, 2, -1; 1, 0, 1]) = some (!![200, 32, -12; 32, 44, 24; -12, 24, 72], 648)
#guard dFraction (!![1, 3; 1, 0; 1, -3] : Matrix (Fin 3) (Fin 2) Int) (!![1, 3] : Matrix (Fin 1) (Fin 2) Int) (!![1, -2; 1, 2; 1, -3; 1, 0] : Matrix (Fin 4) (Fin 2) Int) 2 = some (4/5 : Rat)
#guard Planner.adjugate ((!![1, 3; 1, 0; 1, -3] : Matrix (Fin 3) (Fin 2) Int)ᵀ * !![1, 3; 1, 0; 1, -3]) = some (!![18, 0; 0, 3], 54)
#guard dFraction (!![1, 1, -3; 1, 0, -1; 1, 3, 0; 1, 3, 0] : Matrix (Fin 4) (Fin 3) Int) (!![1, 1, -3] : Matrix (Fin 1) (Fin 3) Int) (!![1, 3, 0; 1, 2, -3; 1, -3, -3; 1, 0, -1] : Matrix (Fin 4) (Fin 3) Int) 3 = some (147/604 : Rat)
#guard Planner.adjugate ((!![1, 1, -3; 1, 0, -1; 1, 3, 0; 1, 3, 0] : Matrix (Fin 4) (Fin 3) Int)ᵀ * !![1, 1, -3; 1, 0, -1; 1, 3, 0; 1, 3, 0]) = some (!![181, -58, 55; -58, 24, -16; 55, -16, 27], 98)
#guard dFraction (!![1, 1; 1, 0; 1, -2] : Matrix (Fin 3) (Fin 2) Int) (!![1, 1] : Matrix (Fin 1) (Fin 2) Int) (!![1, 0; 1, -1; 1, 2; 1, -2] : Matrix (Fin 4) (Fin 2) Int) 2 = some (7/13 : Rat)
#guard Planner.adjugate ((!![1, 1; 1, 0; 1, -2] : Matrix (Fin 3) (Fin 2) Int)ᵀ * !![1, 1; 1, 0; 1, -2]) = some (!![5, 1; 1, 3], 14)
#guard dFraction (!![1, -3, 2] : Matrix (Fin 1) (Fin 3) Int) (!![1, -3, 2] : Matrix (Fin 1) (Fin 3) Int) (!![1, 2, 1; 1, -1, -1; 1, 2, 0; 1, -1, 1] : Matrix (Fin 4) (Fin 3) Int) 0 = none
#guard Planner.adjugate ((!![1, -3, 2] : Matrix (Fin 1) (Fin 3) Int)ᵀ * !![1, -3, 2]) = none

#print axioms prod_le_mean_pow
#print axioms det_le_mean_trace
#print axioms det_le_trace_inv
#print axioms trace_competitor_le
#print axioms det_competitor_le
#print axioms det_competitor_le_of_mul_eq
#print axioms ratio_pow_mul_det_le
#print axioms le_dEfficiency
#print axioms integerLimit_cast
#print axioms gram_posDef
#print axioms shipped_pow_bound
#print axioms shipped_bound
#print axioms step_state
#print axioms adjugate_sound
#print axioms adjugate_complete
#print axioms reduced_mul_eq
#print axioms dFraction_bound
#print axioms dFraction_mem
#print axioms Down.bounds
#print axioms reported_bound

#check @det_competitor_le
#check @shipped_pow_bound
#check @adjugate_sound
#check @adjugate_complete
#check @reported_bound
