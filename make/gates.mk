.PHONY: hooks check-hooks gates metrics-ratchet metrics-baseline golden-openapi golden-exports lint-imports lint-session-commits lint-string-refusals

REPO_GATES_SHA := $(shell sed -n 's/^version *= *"\([0-9a-f]\{40\}\)".*/\1/p' .repo-gates.toml)
REPO_GATES_ENV := uvx --from git+https://github.com/sophieships/repo-gates@$(REPO_GATES_SHA)
REPO_GATES := $(REPO_GATES_ENV) repo-gates

hooks:
	git config core.hooksPath .githooks

check-hooks:
	@if [ "$$(git config --get core.hooksPath || true)" != ".githooks" ]; then \
		echo "Warning: repo hooks are not enabled. Run 'make hooks' to enable .githooks."; \
	fi

gates:
	@status=0; \
	echo "== repo-gates guard"; $(REPO_GATES_ENV) python3 -P scripts/repo_gates_guard.py --base $(BASE_REF) || status=1; \
	echo "== repo-gates file-size"; $(REPO_GATES) file-size --range $(BASE_REF) HEAD || status=1; \
	echo "== repo-gates size"; $(REPO_GATES) size --base $(BASE_REF) || status=1; \
	exit $$status

# CI runs repo-gates in detect-changes.
ifndef GITHUB_ACTIONS
ci-pr: gates
endif

# knip counts an import of the gitignored generated API types as unresolved until they exist.
metrics-ratchet:
	cd frontend && bun run generate:api-types
	$(REPO_GATES) metrics check

metrics-baseline:
	cd frontend && bun run generate:api-types
	cd frontend && bun run lint:feature-imports --prune
	$(REPO_GATES) metrics tighten

golden-openapi:
	GOLDEN_UPDATE=1 $(MAKE) test-unit TEST_PATHS="tests/test_openapi_snapshot.py tests/test_experiment_actions_golden.py"

golden-exports:
	GOLDEN_UPDATE=1 $(MAKE) test-integration TEST_PATHS=tests/test_golden_exports.py

lint-imports:
	cd backend && uv run --no-sync lint-imports --no-logo
	cd frontend && bun run depcruise --config .dependency-cruiser.cjs src

lint-session-commits:
	python3 scripts/check_session_commits.py

lint-string-refusals:
	python3 scripts/check_string_refusals.py
