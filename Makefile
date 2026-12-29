.PHONY: test-contract-conformance ci-performance test-synth analysis-scoring intake-public-set proposer-score test-integration test-unit test-frontend ci-pr help acceptance mcp-serve mcp-guide layout-skeleton ci ci-serial ci-changed test-changed ci-fast ci-scale ci-fault-injection backend-env frontend-env ci-backend ci-backend-unit test-tooling test-tooling-tree ci-backend-docstyle format-backend format-frontend ci-backend-types types-baseline ci-compose ci-conflict-markers ci-frontend ci-frontend-static ci-frontend-test ci-frontend-build ci-integration ci-security coverage coverage-frontend audit-contention-benchmark preview-cost-benchmark publish-images

help:
	@echo "Local CI targets:"
	@echo "  make ci                    Run the local gate as a"
	@echo "                             parallel lane graph (scripts/ci_gate.py): backend unit+style,"
	@echo "                             frontend static/test/build, integration, security"
	@echo "  make ci-serial             The same lanes one after another (diagnosis, small machines)"
	@echo "  make ci-changed BASE_REF=origin/main  Run only diff-owned lanes (fail-open)"
	@echo "  make ci-pr BASE_REF=origin/main  The pull-request gate: static checks, the core set and"
	@echo "                             capped selected tests; a sensitive diff runs its full lanes instead"
	@echo "  make test-contract-conformance  Golden OpenAPI conformance lanes with the generative sweep"
	@echo "                             (CI runs it nightly); CONFORMANCE_PATHS selects lane files"
	@echo "  make check-changed-api BASE_REF=origin/main  Build conformance cases for changed API operations"
	@echo "  make test-integration TEST_PATHS=tests/test_example.py  Selected integration tests"
	@echo "  make test-changed BASE_REF=origin/main  Inner loop: the ci-pr bounded gate for the diff"
	@echo "                             (incl. uncommitted); a sensitive diff stays bounded"
	@echo "  make ci-fast               The no-services subset of ci (skips integration, security)"
	@echo "  make ci-backend            Run backend unit, tooling, lint, format and type checks"
	@echo "  make ci-backend-unit       Run backend non-integration product tests"
	@echo "  make test-tooling          Run the CI, ops, lint and repository-script tests (marker: tooling)"
	@echo "  make ci-backend-docstyle   Run backend ruff checks, the format check and the type check"
	@echo "  make format-backend        Sort imports and format backend Python with ruff"
	@echo "  make format-frontend       Sort imports and format frontend code with Biome"
	@echo "  make ci-backend-types      Type-check Python and verify the backend ty baseline"
	@echo "  make types-baseline        Rewrite backend/ty-baseline.json after fixing type errors"
	@echo "  make ci-compose            Validate dev/prod/proto workers, profiles and DB budget"
	@echo "  make ci-frontend           Run frontend lint/typecheck/tests/build"
	@echo "  make ci-frontend-static    Just lint, format check and typecheck"
	@echo "  make ci-frontend-test      Just Vitest (CI_VITEST_WORKERS=4)"
	@echo "  make ci-frontend-build     Just the production build and its per-route JavaScript budget"
	@echo "  make frontend-bundle-budget  Record the build's per-route gzip sizes in frontend/bundle-budget.json"
	@echo "  make ci-browser-journey    Chromium journey on the JWT production build and compose test database"
	@echo "  make perf-smoke            Open a run in Chromium"
	@echo "  make ci-conflict-markers   Refuse committed merge-conflict markers"
	@echo "  make ci-doc-style          Check Markdown links and heading anchors"
	@echo "  make doc-style-prune       Remove the files that now pass from scripts/doc-style-exempt.txt"
	@echo "  make ci-integration        Run Postgres-backed backend checks (needs the compose db on 5532;"
	@echo "                             TEST_DATABASE_URL / TEST_MIGRATION_DATABASE_URL default to a checkout-owned database)"
	@echo "  make ci-security           Run backend dependency audit"
	@echo "  make canonical-unit-rollout  Preview/apply a reviewed global catalog and historical assay plan"
	@echo "  make pilot-catalogue       Inspect the catalogue or validate an explicit reviewed pilot plan"
	@echo "  make scientific-readiness  Inventory historical units or apply one reviewed workspace batch"
	@echo "  make ci-scientific         Run scientific corpus and independent scalar/unit goldens"
	@echo "  make ci-gf07               Run the sample mean example without a database"
	@echo "  make ci-scientific-candidate-verify  Check complete candidates for an explicit invocation"
	@echo "  make ci-scientific-versions BASE_REF=origin/main  Fail when a regression response changed"
	@echo "                             and neither EVALUATOR_VERSION nor RESOLVER_VERSION moved"
	@echo "  make ci-support-proof      Compile the Lean proofs and replay production decisions;"
	@echo "                             needs Lean, not part of ci, CI runs it for changes to its inputs"
	@echo "  make ci-performance        Run isolated wall-clock budgets on an idle machine"
	@echo "  make test-synth            Run the synthetic-data generator tests (marker: synth);"
	@echo "                             not part of ci, run nightly and by a pull request that changes them"
	@echo "  make analysis-scoring CORPUS=DIR  Score the analysis against generator truth on a corpus"
	@echo "                             directory; non-zero on a tolerance breach"
	@echo "  make intake-public-set     Download and verify the public intake files into"
	@echo "                             backend/generated-data/ and report the plain CSV parser and the proposer per file"
	@echo "                             and the workbook reader per sheet; not in CI"
	@echo "  make proposer-score        Score deterministic or saved drafts and held-out exports"
	@echo "                             (DRAFTS=JSONL, LEDGER=JSONL, INPUTS=DIR; keep private pilot exports out of git); not in CI"
	@echo "  make ci-scale              Run production-sized Postgres scale scenarios (marker: scale);"
	@echo "                             not part of ci, run before releases and after data-path changes"
	@echo "  make ci-fault-injection    Run the process-level ingestion fault suite serially;"
	@echo "                             these tests also run as part of ci-integration"
	@echo "  make coverage              Run backend unit + integration coverage and write HTML and XML"
	@echo "  make coverage-frontend     Run frontend unit tests with coverage and write lcov"
	@echo "  make acceptance            Run guarded local acceptance twice"
	@echo "  make test-db-check         Validate explicit disposable test DSNs"
	@echo "  make test-db-create        Create the validated test database"
	@echo "  make test-db-reset         Recreate only the validated test database"
	@echo "  make test-db-migrate       Migrate only the validated test database"
	@echo "  make test-db-prune         Drop the validated test database's leftover siblings"
	@echo "                             (worker and template databases; keeps the base)"
	@echo "                             PRUNE_ARGS='--all-test-databases' lists every test database"
	@echo "  make dev-db-rebuild        Recreate and seed the validated local development database"
	@echo "  make db-worker-diagnostics Read-only lease, transaction, and audit-wait report"
	@echo "  make stuck-states          Read-only list of rows past their deadline or whose owner is absent"
	@echo "  make audit-contention-benchmark Measure production ingestion on an explicit test DB"
	@echo "  make preview-cost-benchmark Time and size inline response previews on the test DB"
	@echo "                             PREVIEW_COST_ARGS='--points 365 --methods rate:v1'"
	@echo "  make db-inventory          Read-only development database inventory"
	@echo "  make db-performance-baseline  Redacted read-only storage/query/connection report"
	@echo "  make db-compile-statements Print the four baseline query shapes as placeholder SQL"
	@echo "                             COMPILE_ARGS='--shape dense-run --script explain' emits a psql script"
	@echo "  make db-backup             Back up DATABASE_URL without changing it"
	@echo "  make retained-storage      Measure the retained volume or apply one reviewed allowance"
	@echo "                             STORAGE_ARGS='--workspace UUID --output /private/new-dir'"
	@echo "  make retained-reconcile    Report stale upload reservations; RECONCILE_ARGS='--apply' releases them"
	@echo "  make mcp-serve             Serve the local stdio MCP adapter for one delegated session"
	@echo "                             (FERMPLOT_API_ORIGIN, FERMPLOT_API_TOKEN, FERMPLOT_WORKSPACE_ID)"
	@echo "  make mcp-guide             Regenerate docs/contracts/mcp/tools.json from the tool definitions"
	@echo "  make layout-skeleton       Build layout_skeleton.pyz, the one file a site runs to share"
	@echo "                             the layouts of linked delimited and .xlsx exports with just"
	@echo "                             Python 3.9 or later (LAYOUT_SKELETON_OUT=PATH)"
	@echo "  make metrics-ratchet       Fail if an architecture metric regressed against scripts/metrics-baseline.json"
	@echo "  make metrics-baseline      Tighten the baseline to every metric that improved"
	@echo "  make lint-review-rules     Check backend test assertions against the constant-assert allowlist"
	@echo "  make lint-session-commits  Fail on a session commit outside the runners not in"
	@echo "                             backend/session-commit-allowlist.txt"
	@echo "  make lint-http-exceptions  Fail on unlisted HTTPException raises and subclass declarations"
	@echo "  make lint-fake-db-doubles  Reject new fake ORM doubles and stale allowlist entries"
	@echo "  make public-text BASE_REF=origin/main  Fail when a commit since BASE_REF names a private detail"
	@echo "  make hooks                 Enable .githooks (file-size cap, type check, doc links, public text) for this clone"
	@echo "  make check-hooks           Warn if .githooks is not enabled"
	@echo "Release targets:"
	@echo "  make publish-images        Dispatch the image publish workflow for main's head"
	@echo "                             (PUBLISH_SHA=<full sha> publishes an older main commit)"

CI_GATE_ARGS ?=
ci:
	python3 scripts/ci_gate.py $(CI_GATE_ARGS) ci

ci-serial: ci-doc-style lint-fake-db-doubles ci-backend ci-compose ci-conflict-markers ci-frontend ci-integration ci-security

BASE_REF ?= origin/main
ci-changed:
	@targets="$$(python3 scripts/ci_changed.py --base-ref "$(BASE_REF)" --format targets)" || exit; \
	if [ -z "$$targets" ]; then echo "ci-changed: no lane reads this diff."; exit 0; fi; \
	python3 scripts/ci_gate.py $(CI_GATE_ARGS) $$targets

# CI_PR_DIFF=--github keeps the hosted gate on the event's original base and head.
CI_PR_DIFF ?= --base-ref "$(BASE_REF)"
CI_PR_LANES ?= all
ci-pr:
	python3 scripts/test_changed.py $(CI_PR_DIFF) --gate --lanes "$(CI_PR_LANES)"

.PHONY: check-changed-api
check-changed-api:
	$(BACKEND_SYNC)
	UV_NO_SYNC=1 uv run --project backend python scripts/check_changed_api.py $(CI_PR_DIFF)

test-changed:
	python3 scripts/test_changed.py --base-ref "$(BASE_REF)"

ci-fast:
	python3 scripts/ci_gate.py $(CI_GATE_ARGS) ci-fast

acceptance:
	@echo "Requires Bun plus explicit TEST_DATABASE_URL and TEST_MIGRATION_DATABASE_URL."
	$(BACKEND_SYNC)
	$(FRONTEND_INSTALL)
	cd backend && UV_NO_SYNC=1 uv run python -m scripts.run_acceptance

# CI_ENV_READY=1 (set by scripts/ci_gate.py after the env lanes) skips the per-lane sync:
# a lane-specific `uv sync --group` uninstalls packages a concurrent lane is using.
BACKEND_GROUPS := --group test --group lint --group mcp
ifeq ($(CI_ENV_READY),1)
BACKEND_SYNC := true
FRONTEND_INSTALL := true
else
BACKEND_SYNC := cd backend && uv sync --locked --no-dev $(BACKEND_GROUPS)
FRONTEND_INSTALL := cd frontend && bun install --frozen-lockfile
endif

backend-env:
	cd backend && uv sync --locked --no-dev $(BACKEND_GROUPS)

# stdout is the MCP protocol channel: nothing else may print to it while serving, so the
# recipe is silent and the dependency sync (the same groups as every other target, so a
# shared venv loses nothing) reports on stderr.
mcp-serve:
	@$(BACKEND_SYNC) 1>&2
	@cd backend && UV_NO_SYNC=1 uv run python -m app.mcp

mcp-guide:
	$(BACKEND_SYNC)
	cd backend && UV_NO_SYNC=1 uv run python -m app.mcp.guide ../docs/contracts/mcp

LAYOUT_SKELETON_OUT ?= layout_skeleton.pyz

# Source only, no __pycache__: a site reads the archive before running it on its data.
layout-skeleton:
	python3 -c 'import sys, zipapp; zipapp.create_archive("scripts/layout_skeleton", sys.argv[1], interpreter="/usr/bin/env python3", filter=lambda path: path.suffix == ".py")' "$(LAYOUT_SKELETON_OUT)"

frontend-env:
	cd frontend && bun install --frozen-lockfile

ci-backend: ci-backend-unit test-tooling ci-backend-docstyle

# `env -u`: backend/tests/conftest.py switches to integration mode at import time
# when TEST_DATABASE_URL is set, so an exported DSN would silently change this lane.
CI_UNIT_WORKERS ?= 4
UNIT_PYTEST_ARGS := -n $(CI_UNIT_WORKERS) --dist=worksteal
# CORE_ONLY_TEST_PATHS narrows the gate's selected files, never a whole suite.
WHOLE_UNIT_ENV := env -u TEST_DATABASE_URL -u TEST_MIGRATION_DATABASE_URL -u CORE_ONLY_TEST_PATHS UV_NO_SYNC=1 RATE_LIMIT_DATA=2/minute
ci-backend-unit:
	$(BACKEND_SYNC)
	cd backend && $(WHOLE_UNIT_ENV) uv run pytest $(UNIT_PYTEST_ARGS) tests -m "not tooling and not integration and not performance and not synth"

# Collecting only the marked files skips importing the product tests.
TOOLING_MARKER := tooling
TOOLING_PYTEST_ARGS ?=
test-tooling:
	$(BACKEND_SYNC)
	cd backend && $(WHOLE_UNIT_ENV) uv run python -m pytest $(UNIT_PYTEST_ARGS) $(TOOLING_PYTEST_ARGS) $$(grep -rlw --include='test_*.py' 'pytest.mark.$(TOOLING_MARKER)' tests) -m "$(TOOLING_MARKER) and not integration and not performance and not synth"

# The tooling tests that read the application, test and frontend sources.
test-tooling-tree: TOOLING_MARKER := tooling_tree
test-tooling-tree: test-tooling

test-synth:
	$(BACKEND_SYNC)
	cd backend && env -u TEST_DATABASE_URL -u TEST_MIGRATION_DATABASE_URL UV_NO_SYNC=1 CI_SHARD_DURATIONS_FILE=synth-durations.json uv run pytest $(UNIT_PYTEST_ARGS) --durations=20 tests -m "synth and not integration"

analysis-scoring:
	@test -n "$(CORPUS)" || { echo "analysis-scoring requires CORPUS" >&2; exit 1; }
	$(BACKEND_SYNC)
	cd backend && DATABASE_URL="$(TEST_DATABASE_URL)" UV_NO_SYNC=1 uv run python -m scripts.analysis_scoring.score "$(abspath $(CORPUS))"

intake-public-set:
	$(BACKEND_SYNC)
	cd backend && UV_NO_SYNC=1 uv run python -I scripts/intake_public_set.py

proposer-score:
	$(BACKEND_SYNC)
	cd backend && UV_NO_SYNC=1 uv run python -I scripts/proposer_score.py $(if $(DRAFTS),--drafts "$(abspath $(DRAFTS))") $(if $(LEDGER),--ledger "$(abspath $(LEDGER))") $(if $(INPUTS),--inputs "$(abspath $(INPUTS))")

ci-performance:
	$(BACKEND_SYNC)
	cd backend && env -u TEST_DATABASE_URL -u TEST_MIGRATION_DATABASE_URL UV_NO_SYNC=1 uv run pytest -n 0 --durations=0 tests -m performance

# Use the locked Ruff to prevent version drift.
RUFF_CHECK := cd backend && UV_NO_SYNC=1 uv run ruff check
RUFF_FORMAT := cd backend && UV_NO_SYNC=1 uv run ruff format
TY_CHECK := cd backend && UV_NO_SYNC=1 uv run ty check --baseline ty-baseline.json
TY_ROOT_CHECK := UV_NO_SYNC=1 uv run --project backend ty check --project . --python-platform linux scripts
# The fresh baseline goes to a temporary file, so the check never rewrites the committed one.
TY_BASELINE_CHECK := dir=$$(mktemp -d) && (cd backend && UV_NO_SYNC=1 uv run ty check --baseline "$$dir/ty-baseline.json" --update-baseline >/dev/null) && python3 scripts/check_type_baseline.py --fresh "$$dir/ty-baseline.json"; rc=$$?; rm -rf "$$dir"; exit $$rc
ci-backend-docstyle:
	$(BACKEND_SYNC)
	$(RUFF_CHECK) app/ tests/ scripts/ alembic/
	$(RUFF_FORMAT) --check app/ tests/ scripts/ alembic/
	$(RUFF_CHECK) --config ruff-clock.toml app/
	$(RUFF_CHECK) --config ruff-engines.toml app/ tests/ scripts/ alembic/
	$(MAKE) ci-backend-types CI_ENV_READY=1

format-backend:
	$(BACKEND_SYNC)
	$(RUFF_CHECK) --select I --fix app/ tests/ scripts/ alembic/
	$(RUFF_FORMAT) app/ tests/ scripts/ alembic/

format-frontend:
	cd frontend && bun run format

ci-backend-types:
	$(BACKEND_SYNC)
	$(TY_CHECK)
	$(TY_BASELINE_CHECK)
	$(TY_ROOT_CHECK)

types-baseline:
	$(BACKEND_SYNC)
	$(TY_CHECK) --update-baseline
	@counts=$$(python3 scripts/check_type_baseline.py --count) && $(REPO_GATES) metrics record $$counts

ci-compose:
	python3 scripts/check-worker-compose.py

CI_VITEST_WORKERS ?= 4
ci-frontend: ci-frontend-static ci-frontend-test ci-frontend-build

FRONTEND_STATIC := lint check typecheck
# Each check's output prints whole, in this order; Make 3.81 on macOS has no --output-sync.
ci-frontend-static:
	$(FRONTEND_INSTALL)
	cd frontend && bun run generate:api-types
	@cd frontend && logs=$$(mktemp -d) || exit 1; trap 'rm -rf "$$logs"' EXIT; \
	trap 'kill $$pids; exit 130' INT TERM; pids=; failed=; \
	for name in $(FRONTEND_STATIC); do \
		bun run $$name >"$$logs/$$name" 2>&1 & pids="$$pids $$!"; \
	done; \
	set -- $$pids; \
	for name in $(FRONTEND_STATIC); do \
		wait $$1 || failed="$$failed $$name"; shift; \
		echo "== frontend $$name"; cat "$$logs/$$name"; \
	done; \
	if [ -n "$$failed" ]; then echo "ci-frontend-static failed:$$failed" >&2; exit 1; fi

ci-frontend-test:
	$(FRONTEND_INSTALL)
	cd frontend && VITEST_MAX_WORKERS=$(CI_VITEST_WORKERS) bun run test:run

# FRONTEND_TEST_PATHS arrives shell-quoted: route groups put parentheses in test paths.
test-frontend:
	@test -n "$(FRONTEND_TEST_PATHS)" || { echo "test-frontend requires FRONTEND_TEST_PATHS" >&2; exit 1; }
	$(FRONTEND_INSTALL)
	cd frontend && VITEST_MAX_WORKERS=$(CI_VITEST_WORKERS) bun run test:run $(FRONTEND_TEST_PATHS)

ci-frontend-build:
	$(FRONTEND_INSTALL)
	cd frontend && bun run build
	cd frontend && bun run check:bundle-budget

ci-conflict-markers:
	scripts/check-conflict-markers.sh

CHECKOUT_TAG := $(shell python3 -c 'import hashlib, pathlib; print(hashlib.sha256(str(pathlib.Path.cwd().resolve()).encode()).hexdigest()[:8])')
TEST_DATABASE_URL ?= postgresql+psycopg://fermplot:fermplot@localhost:5532/fermplot_test_$(CHECKOUT_TAG)
TEST_MIGRATION_DATABASE_URL ?= $(TEST_DATABASE_URL)
export TEST_DATABASE_URL TEST_MIGRATION_DATABASE_URL
# RATE_LIMIT_* raised: the suite's bursty upload/verify cases 429 under the defaults.
INTEGRATION_ENV := DATABASE_URL="$(TEST_DATABASE_URL)" MIGRATION_DATABASE_URL="$(TEST_MIGRATION_DATABASE_URL)" RATE_LIMIT_UPLOAD=100/minute UV_NO_SYNC=1
CI_INTEGRATION_WORKERS ?= 6
INTEGRATION_PYTEST_ARGS := -n $(CI_INTEGRATION_WORKERS) --dist=worksteal --durations=20
# The generative conformance sweep runs nightly (.github/workflows/contract-conformance.yml):
# with a fixed seed, every main run would re-find the same open defects.
CONFORMANCE_SWEEP := and not conformance_sweep
INTEGRATION_MARKERS = integration and not scale $(CONFORMANCE_SWEEP)

# No up-front migration: each pytest worker migrates its own template from the
# frozen baseline (backend/tests/conftest.py).
# The guarded runner owns the database through reset, pytest, and successful pruning.
ci-integration: test-db-check
	$(BACKEND_SYNC)
	cd backend && UV_NO_SYNC=1 uv run python -m tests.scientific_regression.report prepare
	cd backend && $(INTEGRATION_ENV) uv run python -m app.db.test_database run --reset -- uv run pytest $(INTEGRATION_PYTEST_ARGS) tests -m "$(INTEGRATION_MARKERS)"
	cd backend && UV_NO_SYNC=1 uv run python -m tests.scientific_regression.report verify

CONFORMANCE_PATHS ?= tests/contract_conformance
test-contract-conformance:
	$(MAKE) test-integration TEST_PATHS="$(CONFORMANCE_PATHS)" CONFORMANCE_SWEEP= PYTEST_ADDOPTS="$(PYTEST_ADDOPTS) -rfEs"

# ci-integration for selected files; a partial run cannot satisfy `report verify`.
# pytest exits 5 when the selected files hold no integration case (a merge-train probe).
TEST_PATHS ?=
test-integration: test-db-check
	@test -n "$(TEST_PATHS)" || { echo "test-integration requires TEST_PATHS" >&2; exit 1; }
	$(BACKEND_SYNC)
	cd backend && UV_NO_SYNC=1 uv run python -m tests.scientific_regression.report prepare
	cd backend && $(INTEGRATION_ENV) uv run python -m app.db.test_database run --reset -- uv run pytest $(INTEGRATION_PYTEST_ARGS) $(TEST_PATHS) -m "$(INTEGRATION_MARKERS)" || [ $$? -eq 5 ]

ci-fault-injection: test-db-check
	$(BACKEND_SYNC)
	cd backend && $(INTEGRATION_ENV) uv run python -m app.db.test_database run --reset -- uv run pytest -n 1 --durations=0 tests/test_ingestion_worker_fault_injection.py -m "integration and fault_injection"

CI_SCALE_WORKERS ?= 1
ci-scale: test-db-check
	$(BACKEND_SYNC)
	cd backend && $(INTEGRATION_ENV) uv run python -m app.db.test_database run --reset -- uv run pytest -n $(CI_SCALE_WORKERS) --dist=worksteal --durations=0 tests -m "integration and scale"

coverage: test-db-check
	$(BACKEND_SYNC)
	cd backend && UV_NO_SYNC=1 uv run coverage erase
	cd backend && UV_NO_SYNC=1 uv run python -m tests.scientific_regression.report prepare
	cd backend && env -u TEST_DATABASE_URL -u TEST_MIGRATION_DATABASE_URL UV_NO_SYNC=1 RATE_LIMIT_DATA=2/minute uv run pytest $(UNIT_PYTEST_ARGS) --cov=app --cov-report= tests -m "not integration and not performance"
	cd backend && $(INTEGRATION_ENV) uv run python -m app.db.test_database run --reset -- uv run pytest $(INTEGRATION_PYTEST_ARGS) --cov=app --cov-append --cov-report=term-missing --cov-report=html --cov-report=xml tests -m "$(INTEGRATION_MARKERS)"
	cd backend && UV_NO_SYNC=1 uv run python -m tests.scientific_regression.report verify

coverage-frontend:
	$(FRONTEND_INSTALL)
	cd frontend && VITEST_MAX_WORKERS=$(CI_VITEST_WORKERS) bun run test:coverage

AUDIT_BENCHMARK_ARGS ?=
audit-contention-benchmark: test-db-check
	cd backend && $(INTEGRATION_ENV) uv run python -m scripts.performance.audit_contention $(AUDIT_BENCHMARK_ARGS)

PREVIEW_COST_ARGS ?=
preview-cost-benchmark: test-db-check
	cd backend && $(INTEGRATION_ENV) uv run python -m app.db.test_database run --reset -- uv run python -m scripts.performance.preview_cost $(PREVIEW_COST_ARGS)

# --python: uvx alone picks the newest Python on the machine, which pip-audit may
# not bootstrap on yet. The line-count guard catches an export that produced nothing.
AUDIT_REQUIREMENTS ?= /tmp/fermplot-requirements.txt
ci-security:
	cd backend && uv export --locked --no-dev --no-emit-project -o "$(AUDIT_REQUIREMENTS)"
	@count=$$(grep -cve '^\s*#' -e '^\s*$$' "$(AUDIT_REQUIREMENTS)" || true); \
	if [ "$$count" -lt 5 ]; then echo "uv export produced only $$count non-trivial lines; expected production dependencies" >&2; head -20 "$(AUDIT_REQUIREMENTS)"; exit 1; fi
	uvx --python "$$(cat backend/.python-version)" pip-audit --require-hashes --disable-pip -r "$(AUDIT_REQUIREMENTS)"

include make/*.mk
