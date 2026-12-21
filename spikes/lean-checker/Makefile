export LEAN_PATH := .build
LEAN := lean -DwarningAsError=true

.PHONY: check run gram-check gram-run
check: .build/Main.olean
	leanchecker -v Bounds Checker Input Main
	$(LEAN) Audit.lean
	$(LEAN) Tests.lean

gram-check: check .build/GramMain.olean
	leanchecker -v Linear Gram Contrast Fit Surface GramMain
	$(LEAN) GramAudit.lean
	$(LEAN) GramTests.lean

run: .build/Input.olean
	$(LEAN) --run Main.lean "$(PROBLEM)" "$(CERT)"

gram-run: .build/Surface.olean .build/Contrast.olean .build/Input.olean
	$(LEAN) --run GramMain.lean "$(PROBLEM)" "$(CERT)"

.build/Checker.olean .build/Linear.olean: .build/Bounds.olean
.build/Input.olean: .build/Checker.olean
.build/Main.olean: .build/Input.olean
.build/Gram.olean .build/Contrast.olean: .build/Linear.olean
.build/Fit.olean: .build/Gram.olean .build/Checker.olean
.build/Surface.olean: .build/Fit.olean
.build/GramMain.olean: .build/Surface.olean .build/Contrast.olean .build/Input.olean
.build/%.olean: %.lean lean-toolchain
	@mkdir -p .build
	$(LEAN) -o $@ $<
