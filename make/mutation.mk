.PHONY: ci-mutation

MUTATION_FLOOR := 87
MUTMUT := cd backend && env -u TEST_DATABASE_URL -u TEST_MIGRATION_DATABASE_URL UV_NO_SYNC=1 uv run mutmut

# Mutmut can reuse verdicts and copied dependencies after tests change.
ci-mutation:
	cd backend && uv sync --locked --no-dev $(BACKEND_GROUPS) --group test-audit
	git clean -fdX -- "$(abspath backend/mutants)"
	$(MUTMUT) run --max-children $(CI_UNIT_WORKERS)
	$(MUTMUT) export-cicd-stats
	cd backend && uv run --no-sync python -m scripts.test_audit.mutation_floor $(MUTATION_FLOOR)
