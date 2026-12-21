export LEAN_PATH := .build
LEAN := lean -DwarningAsError=true

.PHONY: check run gram-check gram-run box-check box-run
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

box-run: .build/BoxDecision.olean .build/StudyInput.olean
	$(LEAN) --run BoxMain.lean "$(PROBLEM)" "$(CERT)"

box-check: gram-check .build/BoxMain.olean .build/BoxTranslation.olean
	leanchecker -v Bernstein Degree Tensor BoxModel BoxCover BoxDecision BoxMain BoxTranslation
	$(LEAN) BoxAudit.lean
	$(LEAN) BoxTests.lean

.build/Checker.olean .build/Linear.olean: .build/Bounds.olean
.build/Input.olean: .build/Checker.olean
.build/Main.olean: .build/Input.olean
.build/Gram.olean .build/Contrast.olean: .build/Linear.olean
.build/Fit.olean: .build/Gram.olean .build/Checker.olean
.build/Surface.olean: .build/Fit.olean
.build/StudyInput.olean: .build/Surface.olean .build/Input.olean
.build/GramMain.olean: .build/StudyInput.olean .build/Contrast.olean
.build/Bernstein.olean: .build/Bounds.olean
.build/BoxModel.olean: .build/Surface.olean
.build/Degree.olean: .build/Surface.olean .build/Bernstein.olean
.build/Tensor.olean: .build/Degree.olean
.build/BoxCover.olean: .build/Tensor.olean .build/BoxModel.olean
.build/BoxDecision.olean: .build/BoxCover.olean
.build/BoxMain.olean: .build/BoxDecision.olean .build/StudyInput.olean
.build/BoxTranslation.olean: .build/BoxDecision.olean

.build/%.olean: %.lean lean-toolchain
	@mkdir -p .build
	$(LEAN) -o $@ $<
