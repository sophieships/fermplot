.PHONY: ci-support-proof

SUPPORT_PROOF := verification/support

# -B compiles every module again, so an earlier build cannot stand in for this one.
ci-support-proof:
	@want="$$(sed 's/.*:v//' "$(SUPPORT_PROOF)/lean-toolchain")"; \
	case "$$(cd "$(SUPPORT_PROOF)" && lean --version)" in \
		"Lean (version $$want,"*) ;; \
		*) echo "ci-support-proof needs Lean $$want on PATH. elan installs the version in $(SUPPORT_PROOF)/lean-toolchain." >&2; exit 1 ;; \
	esac
	$(BACKEND_SYNC)
	$(MAKE) -B -j1 -C "$(SUPPORT_PROOF)" check
