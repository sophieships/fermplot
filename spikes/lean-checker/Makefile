export LEAN_PATH := .build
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
	leanchecker -v Bernstein Degree Tensor BoxModel SupportGap BoxCover BoxDecision BoxVerify BoxMain BoxTranslation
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
.build/Tensor.olean: .build/Degree.olean
.build/SupportGap.olean: .build/BoxModel.olean
.build/BoxCover.olean: .build/SupportGap.olean
.build/BoxDecision.olean: .build/BoxCover.olean
.build/BoxMain.olean: .build/BoxVerify.olean
.build/BoxVerify.olean: .build/BoxDecision.olean .build/StudyInput.olean
.build/GapVerify.olean: .build/BoxVerify.olean
.build/Binary64.olean .build/Quantile.olean: .build/Bounds.olean
.build/Live.olean: .build/BoxVerify.olean .build/Quantile.olean .build/Binary64.olean
.build/BoxTranslation.olean: .build/BoxDecision.olean
.build/Interpolation.olean: .build/BoxModel.olean
.build/Aggregation.olean: .build/Live.olean
.build/Verdict.olean: .build/Interpolation.olean .build/Aggregation.olean

.build/%.olean: %.lean lean-toolchain
	@mkdir -p .build
	$(LEAN) -o $@ $<

COMMON := Bounds Checker Input Linear Gram Fit Surface StudyInput Bernstein Degree Tensor BoxModel SupportGap BoxCover BoxDecision BoxVerify
.build/%.o: .build/%.olean
	$(LEAN) -c .build/$*.c $*.lean
	leanc -O2 -c -o $@ .build/$*.c
.build/box: $(addprefix .build/,$(addsuffix .o,$(COMMON) BoxMain))
	leanc -o $@ $^
.build/live: $(addprefix .build/,$(addsuffix .o,$(COMMON) Binary64 Quantile Live))
	leanc -o $@ $^

.PHONY: native live-check
native: .build/box .build/live
live-check: box-check gap-check .build/Verdict.olean
	leanchecker -v Binary64 Quantile Live Interpolation Aggregation Verdict
	$(LEAN) LiveAudit.lean
	$(LEAN) LiveTests.lean
	python3 check_quantiles.py
