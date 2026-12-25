export LEAN_PATH := .build
export LEAN_NUM_THREADS ?= 1
export PYTHONDONTWRITEBYTECODE := 1
BACKEND ?= ../../backend
PYTHON ?= $(BACKEND)/.venv/bin/python
RUN := PYTHONPATH="$(abspath $(BACKEND))" OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 $(PYTHON) -B
LEAN := lean -DwarningAsError=true

.PHONY: check run gram-check gram-run box-check box-run gap-check
check: .build/Main.olean
	leanchecker -v Bounds Checker Input Main
	$(LEAN) Audit.lean
	$(LEAN) Tests.lean

gram-check: check .build/GramMain.olean
	leanchecker -v Linear Gram Contrast Fit Surface StudyInput GramMain
	$(LEAN) GramAudit.lean
	$(LEAN) GramTests.lean

run: .build/Input.olean
	$(LEAN) --run Main.lean "$(PROBLEM)" "$(CERT)"

gram-run: .build/StudyInput.olean .build/Contrast.olean
	$(LEAN) --run GramMain.lean "$(PROBLEM)" "$(CERT)"

box-run: .build/BoxVerify.olean
	$(LEAN) --run BoxMain.lean "$(PROBLEM)" "$(CERT)"

box-check: gram-check .build/BoxMain.olean .build/BoxTranslation.olean
	leanchecker -v Bernstein Degree Tensor BoxModel SupportGap SOS BoxCover BoxDecision BoxVerify BoxMain BoxTranslation
	$(LEAN) BoxAudit.lean
	$(LEAN) BoxTests.lean

gap-check: .build/GapVerify.olean
	$(LEAN) -o .build/GapAudit.olean GapAudit.lean
	leanchecker -v SupportGap GapVerify GapAudit
	$(LEAN) GapTests.lean

.build/Checker.olean .build/Linear.olean: .build/Bounds.olean
.build/Input.olean: .build/Checker.olean
.build/Main.olean: .build/Input.olean
.build/Gram.olean .build/Contrast.olean: .build/Linear.olean
.build/Fit.olean: .build/Gram.olean .build/Checker.olean
.build/Surface.olean: .build/Fit.olean
.build/StudyInput.olean: .build/Surface.olean .build/Input.olean
.build/GramMain.olean: .build/StudyInput.olean .build/Contrast.olean
.build/Bernstein.olean: .build/Bounds.olean
.build/BoxModel.olean: .build/Tensor.olean
.build/Degree.olean: .build/Surface.olean .build/Bernstein.olean
.build/Tensor.olean: .build/Degree.olean .build/Bernstein.olean .build/Linear.olean
.build/SupportGap.olean .build/SOS.olean: .build/BoxModel.olean
.build/BoxCover.olean: .build/SupportGap.olean .build/SOS.olean
.build/BoxDecision.olean: .build/BoxCover.olean
.build/BoxMain.olean: .build/BoxVerify.olean
.build/BoxVerify.olean: .build/BoxDecision.olean .build/StudyInput.olean
.build/GapVerify.olean: .build/BoxVerify.olean
.build/Binary64.olean .build/Quantile.olean: .build/Bounds.olean
.build/NearestGrid.olean: .build/Binary64.olean
.build/Nearest.olean: .build/NearestGrid.olean
.build/MeanRound.olean: .build/Nearest.olean
.build/Factorial.olean: .build/BoxModel.olean
.build/Live.olean: .build/Factorial.olean .build/BoxVerify.olean .build/Quantile.olean .build/Binary64.olean
.build/BoxTranslation.olean: .build/BoxDecision.olean
.build/Interpolation.olean: .build/BoxModel.olean
.build/Aggregation.olean: .build/Live.olean
.build/Verdict.olean: .build/Interpolation.olean .build/Aggregation.olean

.build/%.olean: %.lean lean-toolchain
	@mkdir -p .build
	$(LEAN) -o $@ $<

COMMON := Bounds Checker Input Linear Gram Fit Surface StudyInput Bernstein Degree Tensor BoxModel SupportGap SOS BoxCover BoxDecision BoxVerify
.build/%.o: .build/%.olean
	$(LEAN) -c .build/$*.c $*.lean
	leanc -O2 -c -o $@ .build/$*.c
.build/box: $(addprefix .build/,$(addsuffix .o,$(COMMON) BoxMain))
	leanc -o $@ $^
.build/live: $(addprefix .build/,$(addsuffix .o,$(COMMON) Factorial Binary64 Quantile Live))
	leanc -o $@ $^

.PHONY: native live-check
native: .build/box .build/live
live-check: box-check gap-check .build/Verdict.olean .build/MeanRound.olean
	leanchecker -v Factorial Binary64 NearestGrid Nearest MeanRound Quantile Live Interpolation Aggregation Verdict
	$(LEAN) LiveAudit.lean
	$(LEAN) LiveTests.lean
	python3 check_quantiles.py

MATRIX := Bounds Checker Input Linear Gram Fit Surface StudyInput
COVARIANCE := RowNorm Covariance
.build/RowNorm.olean .build/AffineBounds.olean: .build/Linear.olean
.build/Covariance.olean: .build/RowNorm.olean .build/Gram.olean
.build/CovarianceMain.olean: .build/Covariance.olean .build/StudyInput.olean
.build/FitBounds.olean .build/StableSupport.olean: .build/Covariance.olean
.build/Sensitivity.olean: .build/Gram.olean
.build/Efficiency.olean: .build/Sensitivity.olean .build/StudyInput.olean
.build/EfficiencyMain.olean: .build/Efficiency.olean
.build/LeaveOneOut.olean: .build/Interpolation.olean
.build/FloatStep.olean: .build/Nearest.olean .build/Linear.olean
.build/FloatDot.olean: .build/FloatStep.olean .build/RowNorm.olean
.build/Natural.olean: .build/Verdict.olean

.build/covariance: $(addprefix .build/,$(addsuffix .o,$(MATRIX) $(COVARIANCE) CovarianceMain))
	leanc -o $@ $^
.build/efficiency: $(addprefix .build/,$(addsuffix .o,$(MATRIX) Sensitivity Efficiency EfficiencyMain))
	leanc -o $@ $^

.PHONY: matrix-check mathlib-check
matrix-check: .build/CovarianceMain.olean .build/EfficiencyMain.olean .build/FitBounds.olean
	leanchecker -v $(COVARIANCE) CovarianceMain Sensitivity Efficiency EfficiencyMain FitBounds
	$(LEAN) CovarianceTests.lean
	$(LEAN) EfficiencyTests.lean
	$(LEAN) FitBoundsTests.lean

mathlib-check: .build/Natural.olean .build/Nearest.olean
	$(MAKE) -C mathlib check

.build/SupportMain.olean: .build/StableSupport.olean .build/StudyInput.olean
.build/FitAuditMain.olean: .build/FitBounds.olean .build/StudyInput.olean
.build/support: $(addprefix .build/,$(addsuffix .o,$(MATRIX) $(COVARIANCE) StableSupport SupportMain))
	leanc -o $@ $^
.build/fit-audit: $(addprefix .build/,$(addsuffix .o,$(MATRIX) $(COVARIANCE) FitBounds FitAuditMain))
	leanc -o $@ $^

.PHONY: proofs replay-matrices replay-live
MODULES := $(basename $(notdir $(wildcard *.lean)))
proofs: $(addprefix .build/,$(addsuffix .olean,$(MODULES)))
	leanchecker -v $(MODULES)
	python3 audit_proofs.py --self-test
	python3 audit_proofs.py .build
	python3 check_quantiles.py

replay-matrices: .build/fit-audit .build/covariance .build/efficiency .build/support
	$(RUN) replay_fit.py
	$(RUN) replay_covariance.py .build/covariance
	$(RUN) replay_efficiency.py
	$(RUN) replay_support.py

replay-live: native
	@test -n "$(CAPTURES)" || { echo "Set CAPTURES to the directory from test_live.py"; exit 1; }
	python3 check_sos.py
	python3 exercise.py "$(CAPTURES)"

.build/AffineTests.olean: .build/AffineBounds.olean
.build/Audit.olean: .build/Main.olean
.build/BoxAudit.olean: .build/BoxMain.olean .build/BoxTranslation.olean
.build/BoxTests.olean: .build/BoxMain.olean .build/BoxTranslation.olean
.build/CovarianceTests.olean: .build/CovarianceMain.olean
.build/EfficiencyTests.olean: .build/EfficiencyMain.olean
.build/FactorialTests.olean: .build/Factorial.olean
.build/FitBoundsTests.olean: .build/FitBounds.olean
.build/GapAudit.olean: .build/GapVerify.olean
.build/GapTests.olean: .build/GapVerify.olean
.build/GramAudit.olean: .build/GramMain.olean
.build/GramTests.olean: .build/GramMain.olean
.build/GridTests.olean: .build/Grid.olean
.build/LeaveOneOutAudit.olean: .build/LeaveOneOut.olean
.build/LiveAudit.olean: .build/Verdict.olean .build/MeanRound.olean
.build/LiveTests.olean: .build/Live.olean
.build/NaturalTests.olean: .build/Natural.olean
.build/StableSupportTests.olean: .build/StableSupport.olean
.build/SupportTests.olean: .build/SupportMain.olean
.build/Tests.olean: .build/Main.olean
.build/RowBox.olean: .build/StableSupport.olean .build/Fit.olean
.build/RowBoxTests.olean: .build/RowBox.olean

.PHONY: capture replay-planner oracles
capture:
	CAPTURES="$(CAPTURES)" bash capture.sh

replay-planner: .build/efficiency mathlib-check
	$(RUN) planner_preview.py
	@paths="$$(cd "$(MATHLIB_DIR)" && lake env printenv LEAN_PATH)" && \
	  export LEAN_PATH=".build:mathlib/.build:$$paths" && \
	  $(RUN) replay_determinant.py && $(RUN) replay_preview.py

oracles:
	$(RUN) check_covariance.py
	$(RUN) check_efficiency.py
	$(RUN) fit_records.py
	$(RUN) grid_oracle.py
	$(RUN) interval_oracle.py
	$(RUN) residual_oracle.py
	$(RUN) support_repro.py
	$(RUN) support_sign.py cases
	$(RUN) support_sign.py box 1 8 16 20 0.5 524290.287955870810267322

.build/RowBoxMain.olean: .build/RowBoxOutside.olean .build/StudyInput.olean
.build/row-box: $(addprefix .build/,$(addsuffix .o,$(MATRIX) $(COVARIANCE) StableSupport RowBox RowBoxOutside RowBoxMain))
	leanc -o $@ $^
.build/GridReplay.olean: .build/Grid.olean

.PHONY: replay-grid
replay-grid: .build/GridReplay.olean
	$(RUN) replay_grid.py

.PHONY: replay-witnesses
replay-witnesses: .build/row-box .build/support
	$(RUN) replay_witnesses.py

.build/Press.olean: .build/LeaveOneOut.olean
.build/FitClearance.olean: .build/FitBounds.olean .build/Checker.olean
.build/NestedRSS.olean .build/Reparameterize.olean .build/WidthFloor.olean: .build/Fit.olean
.build/RowOrder.olean: .build/RowBox.olean
.build/GridRegret.olean: .build/Grid.olean
.build/FitClearanceTests.olean: .build/FitClearance.olean
.build/NestedRSSTests.olean: .build/NestedRSS.olean
.build/PressTests.olean: .build/Press.olean
.build/ReparameterizeTests.olean: .build/Reparameterize.olean
.build/RowOrderTests.olean: .build/RowOrder.olean
.build/WidthFloorTests.olean: .build/WidthFloor.olean
.build/GridRegretTests.olean: .build/GridRegret.olean

.PHONY: check-support
check-support: replay-witnesses
	$(RUN) box_support_checks.py
	$(RUN) mixed_support.py planner 8 1224 + control 4 + stress

.build/CornerMaximum.olean .build/RowBoxOutside.olean: .build/RowBox.olean
.build/CornerMaximumTests.olean: .build/CornerMaximum.olean
.build/RowBoxOutsideTests.olean: .build/RowBoxOutside.olean

.PHONY: verify verify-captures
verify: proofs replay-matrices replay-planner replay-grid check-support oracles
	python3 check_sos.py

verify-captures: replay-live
	$(RUN) coding_oracle.py "$(CAPTURES)"
