.PHONY: hooks check-hooks gates public-text metrics-ratchet metrics-baseline golden-openapi golden-exports lint-imports lint-session-commits lint-fake-db-doubles lint-http-exceptions lint-string-refusals lint-review-rules ci-doc-style doc-style-prune

REPO_GATES_SHA := $(shell sed -n 's/^version *= *"\([0-9a-f]\{40\}\)".*/\1/p' .repo-gates.toml)
REPO_GATES := uvx --from git+https://github.com/sophieships/repo-gates@$(REPO_GATES_SHA) repo-gates

hooks:
	git config core.hooksPath .githooks

check-hooks:
	@if [ "$$(git config --get core.hooksPath || true)" != ".githooks" ]; then \
		echo "Warning: repo hooks are not enabled. Run 'make hooks' to enable .githooks."; \
	fi

gates:
	@status=0; \
	echo "== repo-gates guard"; $(REPO_GATES) guard --base $(BASE_REF) || status=1; \
	echo "== repo-gates file-size"; $(REPO_GATES) file-size --range $(BASE_REF) HEAD || status=1; \
	echo "== repo-gates size"; $(REPO_GATES) size --base $(BASE_REF) || status=1; \
	echo "== repo-gates public-text"; $(REPO_GATES) public-text --range $(BASE_REF)..HEAD || status=1; \
	exit $$status

public-text:
	$(REPO_GATES) public-text --range $(BASE_REF)..HEAD

# CI runs repo-gates in detect-changes.
ifndef GITHUB_ACTIONS
ci-pr: gates
endif

CI_UNIT_FALLBACK_WORKERS ?= 3
unexport CI_UNIT_FALLBACK
ifeq ($(CI_UNIT_FALLBACK),1)
test-unit:
	$(MAKE) ci-backend-unit CI_UNIT_FALLBACK=0 CI_UNIT_WORKERS="$(CI_UNIT_FALLBACK_WORKERS)" CORE_ONLY_TEST_PATHS=
ifneq ($(filter tests/test_synth_%,$(TEST_PATHS)),)
	$(MAKE) test-unit CI_UNIT_FALLBACK=0 CI_UNIT_WORKERS="$(CI_UNIT_FALLBACK_WORKERS)" TEST_PATHS="$(filter tests/test_synth_%,$(TEST_PATHS))"
endif
else
# pytest exits 5 when the selected files contain only deselected cases.
test-unit:
	@test -n "$(TEST_PATHS)" || { echo "test-unit requires TEST_PATHS" >&2; exit 1; }
	$(BACKEND_SYNC)
	cd backend && env -u TEST_DATABASE_URL -u TEST_MIGRATION_DATABASE_URL UV_NO_SYNC=1 RATE_LIMIT_DATA=2/minute uv run pytest $(UNIT_PYTEST_ARGS) $(TEST_PATHS) -m "not integration and not performance" || [ $$? -eq 5 ]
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

lint-fake-db-doubles:
	python3 scripts/check_fake_db_doubles.py --base "$(BASE_REF)"

lint-http-exceptions:
	python3 scripts/check_http_exceptions.py

lint-string-refusals:
	python3 scripts/check_string_refusals.py

lint-review-rules:
	python3 scripts/check_review_rules.py

ci-doc-style:
	python3 scripts/check_doc_style.py

doc-style-prune:
	python3 scripts/check_doc_style.py --prune
