export LEAN_PATH := .build
LEAN := lean -DwarningAsError=true

.PHONY: check run
check: .build/Main.olean
	leanchecker -v Bounds Checker Main
	$(LEAN) Audit.lean
	$(LEAN) Tests.lean

run: .build/Checker.olean
	$(LEAN) --run Main.lean "$(PROBLEM)" "$(CERT)"

.build/Checker.olean: .build/Bounds.olean
.build/Main.olean: .build/Checker.olean
.build/%.olean: %.lean lean-toolchain
	@mkdir -p .build
	$(LEAN) -o $@ $<
