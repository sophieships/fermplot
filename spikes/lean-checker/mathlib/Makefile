REVISION := 58f6e1abecd1dd1ec62c854c5c1d0aa266502bcf
LEAN := lean -DwarningAsError=true
STUDENT := AtanBounds AtanWidth StudentIntegral StudentCdf StudentBounds StudentTable RealFit RealVerdict
PLANNER := Determinant Shipped Bareiss Certificate Rounding Scaling DeterminantReplay
MODULES := $(STUDENT) $(PLANNER)
CHECKS := AtanTests StudentTests StudentBoundsTests PlannerAudit ScalingTests

.PHONY: check verify
check:
	@test -n "$(MATHLIB_DIR)" || { echo "Set MATHLIB_DIR to the Mathlib v4.37.1 checkout."; exit 1; }
	@test "$$(git -C "$(MATHLIB_DIR)" rev-parse HEAD)" = "$(REVISION)" || { echo "Expected Mathlib $(REVISION)"; exit 1; }
	@paths="$$(cd "$(MATHLIB_DIR)" && lake env printenv LEAN_PATH)" && \
	  LEAN_PATH=".build:../.build:$$paths" $(MAKE) verify

verify: $(addprefix .build/,$(addsuffix .olean,$(MODULES) $(CHECKS)))
	leanchecker -v $(MODULES) $(CHECKS)
	python3 ../audit_proofs.py .build

.build/AtanWidth.olean: .build/AtanBounds.olean
.build/AtanTests.olean: .build/AtanWidth.olean
.build/StudentCdf.olean: .build/StudentIntegral.olean
.build/StudentBounds.olean: .build/AtanBounds.olean .build/StudentCdf.olean
.build/StudentTable.olean: .build/StudentBounds.olean ../.build/Quantile.olean
.build/StudentTests.olean: .build/StudentCdf.olean
.build/StudentBoundsTests.olean: .build/StudentTable.olean
.build/Shipped.olean: .build/Determinant.olean
.build/Bareiss.olean: .build/Shipped.olean
.build/Certificate.olean: .build/Bareiss.olean
.build/Rounding.olean: .build/Certificate.olean ../.build/Nearest.olean
.build/PlannerAudit.olean: .build/Rounding.olean

.build/%.olean: %.lean ../lean-toolchain
	@mkdir -p .build
	$(LEAN) -o $@ $<

.build/RealFit.olean: .build/StudentCdf.olean ../.build/Verdict.olean
.build/RealVerdict.olean: .build/RealFit.olean .build/StudentTable.olean ../.build/Natural.olean

.build/Scaling.olean .build/DeterminantReplay.olean: .build/Rounding.olean
.build/ScalingTests.olean: .build/Scaling.olean
