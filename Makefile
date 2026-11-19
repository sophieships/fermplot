.PHONY: test-contract-conformance ci-performance test-synth analysis-scoring intake-public-set proposer-score test-integration test-unit test-frontend ci-pr help acceptance mcp-serve mcp-guide layout-skeleton ci ci-serial ci-changed test-changed ci-fast ci-scale ci-scientific ci-scientific-case ci-scientific-unit ci-scientific-versions ci-scientific-candidate-verify ci-fault-injection backend-env frontend-env ci-backend ci-backend-unit ci-backend-docstyle ci-backend-types types-baseline ci-backend-docs-validate ci-compose ci-conflict-markers ci-frontend ci-frontend-static ci-frontend-test ci-frontend-build ci-docs ci-integration ci-security coverage test-db-check test-db-create test-db-reset test-db-migrate test-db-prune audit-contention-benchmark preview-cost-benchmark publish-images ci-retained-restore

help:
	@echo "Local CI targets:"
	@echo "  make ci-retained-restore   Explicit Linux DB/file restore + scalar replay (separate release lane)"
	@echo "  make retained-linux       Run Linux backup/restore with host-owned PostgreSQL 16 clients"
	@echo "  make ci                    Run the whole local gate (= the GitHub CI workflow) as a"
	@echo "                             parallel lane graph (scripts/ci_gate.py): backend unit+style+docs,"
	@echo "                             frontend static/test/build, Sphinx, integration, security"
	@echo "  make ci-serial             The same lanes one after another (diagnosis, small machines)"
	@echo "  make ci-changed BASE_REF=origin/main  Run only diff-owned lanes (fail-open)"
	@echo "  make ci-pr BASE_REF=origin/main  The pull-request gate: static checks, the core set and"
	@echo "                             capped selected tests; a sensitive diff runs its full lanes instead"
	@echo "  make test-contract-conformance  Golden OpenAPI conformance lanes with the generative sweep"
	@echo "                             (CI runs it nightly); CONFORMANCE_PATHS selects lane files"
	@echo "  make test-integration TEST_PATHS=tests/test_example.py  Selected integration tests"
	@echo "  make test-changed BASE_REF=origin/main  Inner loop: the ci-pr bounded gate for the diff"
	@echo "                             (incl. uncommitted); a sensitive diff stays bounded"
	@echo "  make ci-fast               The no-services subset of ci (skips integration, security)"
	@echo "  make ci-backend            Run backend unit/style/doc validation"
	@echo "  make ci-backend-unit       Run backend non-integration tests"
	@echo "  make ci-backend-docstyle   Run backend ruff checks and the type check"
	@echo "  make ci-backend-types      Type-check backend/app against backend/ty-baseline.json"
	@echo "  make types-baseline        Rewrite backend/ty-baseline.json after fixing type errors"
	@echo "  make ci-backend-docs-validate Validate model docstrings"
	@echo "  make ci-compose            Validate dev/prod/proto workers, profiles and DB budget"
	@echo "  make ci-frontend           Run frontend build-arg guard, lint/typecheck/tests/build"
	@echo "  make ci-frontend-static    Just the build-arg guard, lint and typecheck"
	@echo "  make ci-frontend-test      Just Vitest (CI_VITEST_WORKERS=4)"
	@echo "  make ci-frontend-build     Just the production build"
	@echo "  make ci-conflict-markers   Refuse committed merge-conflict markers"
	@echo "  make ci-docs               Build Sphinx docs"
	@echo "  make ci-integration        Run Postgres-backed backend checks (needs the compose db on 5532;"
	@echo "                             TEST_DATABASE_URL / TEST_MIGRATION_DATABASE_URL default to a checkout-owned database)"
	@echo "  make ci-security           Run backend dependency audit"
	@echo "  make canonical-unit-rollout  Preview/apply a reviewed global catalog and historical assay plan"
	@echo "  make pilot-catalogue       Inspect the catalogue or validate an explicit reviewed pilot plan"
	@echo "  make scientific-readiness  Inventory historical units or apply one reviewed workspace batch"
	@echo "  make ci-scientific         Run scientific corpus and independent scalar/unit goldens"
	@echo "  make ci-scientific-candidate-verify  Check complete candidates for an explicit invocation"
	@echo "  make ci-scientific-versions BASE_REF=origin/main  Fail when a regression response changed"
	@echo "                             and neither EVALUATOR_VERSION nor RESOLVER_VERSION moved"
	@echo "  make ci-performance        Run isolated wall-clock budgets on an idle machine"
	@echo "  make test-synth            Run the synthetic-data generator tests (marker: synth);"
	@echo "                             not part of ci, run nightly and by a pull request that changes them"
	@echo "  make analysis-scoring CORPUS=DIR  Score the analysis against generator truth on a corpus"
	@echo "                             directory; non-zero on a tolerance breach (docs/analysis-scoring.md)"
	@echo "  make intake-public-set     Download and verify the public intake files into"
	@echo "                             backend/generated-data/ and report the plain CSV parser and the proposer per file"
	@echo "                             and the workbook reader per sheet; not in CI"
	@echo "  make proposer-score        Score the layout proposer against the synthetic layouts'"
	@echo "                             and stress fixtures' answer profiles; not in CI"
	@echo "  make ci-scale              Run production-sized Postgres scale scenarios (marker: scale);"
	@echo "                             not part of ci, run before releases and after data-path changes"
	@echo "  make ci-fault-injection    Run the process-level ingestion fault suite serially;"
	@echo "                             these tests also run as part of ci-integration"
	@echo "  make coverage              Run backend unit + integration coverage and write HTML"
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
	@echo "  make retained-backup       Snapshot-linked DB dump plus every referenced retained file"
	@echo "                             BACKUP_ARGS='--output /private/new-bundle'"
	@echo "  make retained-restore      Restore a bundle into the new test database named by the test DSNs"
	@echo "                             RESTORE_ARGS='--bundle DIR --destination-root NEWDIR --actor NAME --reason TEXT'"
	@echo "  make mcp-serve             Serve the local stdio MCP adapter for one delegated session"
	@echo "                             (FERMPLOT_API_ORIGIN, FERMPLOT_API_TOKEN, FERMPLOT_WORKSPACE_ID)"
	@echo "  make mcp-guide             Regenerate docs/contracts/mcp/ from the tool definitions"
	@echo "  make layout-skeleton       Build layout_skeleton.pyz, the one file a site runs to share"
	@echo "                             its export's layout (LAYOUT_SKELETON_OUT=PATH)"
	@echo "  make metrics-ratchet       Fail if an architecture metric regressed against scripts/metrics-baseline.json"
	@echo "  make metrics-baseline      Tighten the baseline to every metric that improved"
	@echo "  make lint-session-commits  Fail on a session commit outside the runners not in"
	@echo "                             backend/session-commit-allowlist.txt"
	@echo "  make hooks                 Enable .githooks (the pre-commit file-size cap) for this clone"
	@echo "  make check-hooks           Warn if .githooks is not enabled"
	@echo "Release targets:"
	@echo "  make publish-images        Build and push multi-arch GHCR images from this machine"
	@echo "                             Needs .env.publish for the frontend's NEXT_PUBLIC_* values:"
	@echo "                               cp .env.publish.example .env.publish"
	@echo "                             One-time login for the push credential:"
	@echo "                               gh auth refresh -s write:packages,read:packages"
	@echo "                               gh auth token | docker login ghcr.io -u $(IMAGE_OWNER) --password-stdin"

CI_GATE_ARGS ?=
ci:
	python3 scripts/ci_gate.py $(CI_GATE_ARGS) ci

ci-serial: ci-backend ci-compose ci-conflict-markers ci-frontend ci-docs ci-integration ci-security

BASE_REF ?= origin/main
ci-changed:
	@targets="$$(python3 scripts/ci_changed.py --base-ref "$(BASE_REF)" --format targets)"; \
	if [ -z "$$targets" ]; then echo "ci-changed: no lane reads this diff."; exit 0; fi; \
	python3 scripts/ci_gate.py $(CI_GATE_ARGS) $$targets

# CI_PR_DIFF=--github: the hosted job gates the diff that chose its mode, not one
# recomputed against a base that moved.
CI_PR_DIFF ?= --base-ref "$(BASE_REF)"
ci-pr:
	python3 scripts/test_changed.py $(CI_PR_DIFF) --gate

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
BACKEND_GROUPS := --group test --group docs --group lint --group mcp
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

ci-backend: ci-backend-unit ci-backend-docstyle ci-backend-docs-validate

# `env -u`: backend/tests/conftest.py switches to integration mode at import time
# when TEST_DATABASE_URL is set, so an exported DSN would silently change this lane.
CI_UNIT_WORKERS ?= 4
UNIT_PYTEST_ARGS := -n $(CI_UNIT_WORKERS) --dist=worksteal
ci-backend-unit:
	$(BACKEND_SYNC)
	cd backend && env -u TEST_DATABASE_URL -u TEST_MIGRATION_DATABASE_URL UV_NO_SYNC=1 RATE_LIMIT_DATA=2/minute uv run pytest $(UNIT_PYTEST_ARGS) tests -m "not integration and not performance and not synth"

test-synth:
	$(BACKEND_SYNC)
	cd backend && env -u TEST_DATABASE_URL -u TEST_MIGRATION_DATABASE_URL UV_NO_SYNC=1 uv run pytest $(UNIT_PYTEST_ARGS) tests -m "synth and not integration"

analysis-scoring:
	@test -n "$(CORPUS)" || { echo "analysis-scoring requires CORPUS" >&2; exit 1; }
	$(BACKEND_SYNC)
	cd backend && UV_NO_SYNC=1 uv run python -m scripts.analysis_scoring.score "$(abspath $(CORPUS))"

intake-public-set:
	$(BACKEND_SYNC)
	cd backend && UV_NO_SYNC=1 uv run python -I scripts/intake_public_set.py

proposer-score:
	$(BACKEND_SYNC)
	cd backend && UV_NO_SYNC=1 uv run python -I scripts/proposer_score.py

ci-performance:
	$(BACKEND_SYNC)
	cd backend && env -u TEST_DATABASE_URL -u TEST_MIGRATION_DATABASE_URL UV_NO_SYNC=1 uv run pytest -n 0 --durations=0 tests -m performance

# pytest exits 5 when the selected files contain only deselected cases.
test-unit:
	@test -n "$(TEST_PATHS)" || { echo "test-unit requires TEST_PATHS" >&2; exit 1; }
	$(BACKEND_SYNC)
	cd backend && env -u TEST_DATABASE_URL -u TEST_MIGRATION_DATABASE_URL UV_NO_SYNC=1 RATE_LIMIT_DATA=2/minute uv run pytest $(UNIT_PYTEST_ARGS) $(TEST_PATHS) -m "not integration and not performance" || [ $$? -eq 5 ]

# ruff from the locked `lint` group, not `uvx`, so the enforced version cannot drift from uv.lock.
TY_CHECK := cd backend && UV_NO_SYNC=1 uv run ty check --baseline ty-baseline.json
ci-backend-docstyle:
	$(BACKEND_SYNC)
	cd backend && UV_NO_SYNC=1 uv run ruff check app/ tests/ scripts/ alembic/
	cd backend && UV_NO_SYNC=1 uv run ruff check --config ruff-clock.toml app/
	$(TY_CHECK)
	python3 scripts/check_type_baseline.py

ci-backend-types:
	$(BACKEND_SYNC)
	$(TY_CHECK)
	python3 scripts/check_type_baseline.py

types-baseline:
	$(BACKEND_SYNC)
	$(TY_CHECK) --update-baseline
	$(REPO_GATES) metrics record backend.type_errors=$$(python3 scripts/check_type_baseline.py --count)

ci-backend-docs-validate:
	$(BACKEND_SYNC)
	cd backend && UV_NO_SYNC=1 uv run python -m scripts.validate_model_docstrings

ci-compose:
	python3 scripts/check-worker-compose.py

CI_VITEST_WORKERS ?= 4
ci-frontend: ci-frontend-static ci-frontend-test ci-frontend-build

ci-frontend-static:
	bash scripts/check-next-public-args.sh
	$(FRONTEND_INSTALL)
	cd frontend && bun run lint
	cd frontend && bun run typecheck

ci-frontend-test:
	$(FRONTEND_INSTALL)
	cd frontend && VITEST_MAX_WORKERS=$(CI_VITEST_WORKERS) bun run test:run

# FRONTEND_TEST_PATHS arrives shell-quoted: route groups put parentheses in test paths.
test-frontend:
	@test -n "$(FRONTEND_TEST_PATHS)" || { echo "test-frontend requires FRONTEND_TEST_PATHS" >&2; exit 1; }
	$(FRONTEND_INSTALL)
	cd frontend && VITEST_MAX_WORKERS=$(CI_VITEST_WORKERS) bun run vitest run $(FRONTEND_TEST_PATHS)

# Build through Node, not `bun run build`, to match docker/frontend/Dockerfile.
ci-frontend-build:
	$(FRONTEND_INSTALL)
	cd frontend && node node_modules/next/dist/bin/next build

ci-conflict-markers:
	scripts/check-conflict-markers.sh

ci-docs:
	$(BACKEND_SYNC)
	cd backend/docs/sphinx && UV_NO_SYNC=1 uv run --project ../.. python generate_diagram.py
	cd backend/docs/sphinx && UV_NO_SYNC=1 uv run --project ../.. make html
	test -f backend/docs/sphinx/_build/html/index.html
	test -f backend/docs/sphinx/_build/html/database/models.html
	test -f backend/docs/sphinx/_build/html/database/index.html
	test -f backend/docs/sphinx/_build/html/_static/schema-diagram.svg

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
TEST_PATHS ?=
test-integration: test-db-check
	@test -n "$(TEST_PATHS)" || { echo "test-integration requires TEST_PATHS" >&2; exit 1; }
	$(BACKEND_SYNC)
	cd backend && UV_NO_SYNC=1 uv run python -m tests.scientific_regression.report prepare
	cd backend && $(INTEGRATION_ENV) uv run python -m app.db.test_database run --reset -- uv run pytest $(INTEGRATION_PYTEST_ARGS) $(TEST_PATHS) -m "$(INTEGRATION_MARKERS)"

SCIENTIFIC_REGRESSION_OUTPUT ?= $(CURDIR)/.scientific-regression
export SCIENTIFIC_REGRESSION_OUTPUT
ifeq ($(origin SCIENTIFIC_REGRESSION_INVOCATION), undefined)
SCIENTIFIC_REGRESSION_INVOCATION := $(shell python3 -c 'import uuid; print(uuid.uuid4().hex)')
endif
export SCIENTIFIC_REGRESSION_INVOCATION
SCIENTIFIC_PYTEST_ARGS ?=

ci-scientific-unit:
	$(BACKEND_SYNC)
	cd backend && env -u TEST_DATABASE_URL -u TEST_MIGRATION_DATABASE_URL UV_NO_SYNC=1 uv run pytest -n $(CI_UNIT_WORKERS) --dist=worksteal tests/test_scientific_methods.py tests/test_rate_uncertainty.py tests/test_scientific_specs.py tests/test_unit_conversion.py tests/test_scientific_regression_contract.py -m "not integration and not performance"

ci-scientific-versions:
	python3 scripts/check_scientific_versions.py --base-ref "$(BASE_REF)"

ci-scientific-candidate-verify:
	$(BACKEND_SYNC)
	cd backend && env -u TEST_DATABASE_URL -u TEST_MIGRATION_DATABASE_URL UV_NO_SYNC=1 uv run python -m tests.scientific_regression.report verify-candidate

ci-scientific: ci-scientific-case
	cd backend && UV_NO_SYNC=1 uv run python -m tests.scientific_regression.report verify

ci-scientific-case: ci-scientific-unit test-db-check
	cd backend && UV_NO_SYNC=1 uv run python -m tests.scientific_regression.report prepare
	cd backend && $(INTEGRATION_ENV) uv run python -m app.db.test_database run --reset -- uv run pytest $(INTEGRATION_PYTEST_ARGS) tests/test_scientific_regression.py -m integration $(SCIENTIFIC_PYTEST_ARGS)

ci-fault-injection: test-db-check
	$(BACKEND_SYNC)
	cd backend && $(INTEGRATION_ENV) uv run python -m app.db.test_database run --reset -- uv run pytest -n 1 --durations=0 tests/test_ingestion_worker_fault_injection.py -m "integration and fault_injection"

ci-scale: test-db-check
	$(BACKEND_SYNC)
	cd backend && $(INTEGRATION_ENV) uv run python -m app.db.test_database run --reset -- uv run pytest -n 1 --durations=0 tests -m "integration and scale"

coverage: test-db-check
	$(BACKEND_SYNC)
	cd backend && UV_NO_SYNC=1 uv run coverage erase
	cd backend && UV_NO_SYNC=1 uv run python -m tests.scientific_regression.report prepare
	cd backend && env -u TEST_DATABASE_URL -u TEST_MIGRATION_DATABASE_URL UV_NO_SYNC=1 RATE_LIMIT_DATA=2/minute uv run pytest --cov=app --cov-report= tests -m "not integration and not performance"
	cd backend && $(INTEGRATION_ENV) uv run python -m app.db.test_database run --reset -- uv run pytest $(INTEGRATION_PYTEST_ARGS) --cov=app --cov-append --cov-report=term-missing --cov-report=html tests -m "$(INTEGRATION_MARKERS)"
	cd backend && UV_NO_SYNC=1 uv run python -m tests.scientific_regression.report verify

# UV_NO_SYNC: a plain `uv run` re-syncs the default dev groups, undoing the lane's sync.
test-db-check:
	cd backend && UV_NO_SYNC=1 uv run python -m app.db.test_database check

test-db-create:
	cd backend && uv run python -m app.db.test_database create

test-db-reset:
	cd backend && uv run python -m app.db.test_database reset

test-db-migrate:
	cd backend && uv run python -m app.db.test_database run -- uv run alembic upgrade head

# PRUNE_ARGS='--all-test-databases --yes' sweeps every disposable test database
# on the server, including bases other worktrees are still using.
PRUNE_ARGS ?=
test-db-prune:
	cd backend && uv run python -m app.db.test_database prune $(PRUNE_ARGS)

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
	uvx --python "$$(cat backend/.python-version)" pip-audit -r "$(AUDIT_REQUIREMENTS)"

IMAGE_OWNER ?= sophieships
GIT_SHA := $(shell git rev-parse --short HEAD 2>/dev/null)
# Spelled out, not piped: a failing `git status` must read as unknown, not clean.
# Under FORCE=1 this parse-time value is the only dirty signal.
GIT_DIRTY := $(shell s="$$(git status --porcelain --untracked-files=normal 2>/dev/null)" || echo unknown; [ -z "$$s" ] || echo dirty)
# `=` not `?=`: IMAGE_TAG is an environment variable of the compose stack (.env.example),
# so `?=` would publish under whatever tag the local stack last exported.
IMAGE_TAG = sha-$(GIT_SHA)$(if $(GIT_DIRTY),-$(GIT_DIRTY))
# `:=` not `?=`: BUILDX_BUILDER is a buildx environment variable, and a shell's
# `default` builder cannot build multi-platform.
BUILDX_BUILDER := fermplot-multiarch
# NEXT_PUBLIC_* values are compiled into the client bundle, so they must be build args (#491).
# .env.publish is sourced in the recipe shell, not `-include`d: an include overrides the
# assignments above it, so a stray IMAGE_TAG line in it would redirect the push.
# PUBLISH_ENV_VARS is the single list; scripts/check-next-public-args.sh checks it against
# the Dockerfile ARGs and .env.publish.example.
PUBLISH_ENV_FILE ?= .env.publish
PUBLISH_ENV_VARS := NEXT_PUBLIC_API_URL NEXT_PUBLIC_AUTH_MODE NEXT_PUBLIC_DOCS_URL
REPO_URL := https://github.com/$(IMAGE_OWNER)/fermplot
BACKEND_IMAGE := ghcr.io/$(IMAGE_OWNER)/fermplot-backend
FRONTEND_IMAGE := ghcr.io/$(IMAGE_OWNER)/fermplot-frontend

# Add a --build-arg here for every new ARG in docker/{backend,frontend}/Dockerfile; only
# NEXT_PUBLIC_* names are checked by scripts/check-next-public-args.sh.
# A registry cache export failure is only a buildx WARNING: a twenty-minute publish means
# write access to :buildcache is gone.
publish-images:
	@if [ -z "$(GIT_SHA)" ]; then \
		echo "publish-images: cannot resolve HEAD; refusing to publish an image tagged 'sha-'." >&2; \
		exit 1; \
	fi
	@if [ ! -r "./$(PUBLISH_ENV_FILE)" ]; then \
		echo "publish-images: cannot read $(PUBLISH_ENV_FILE), so every NEXT_PUBLIC_* build arg below would be blank and the image would ship the in-app defaults. Run:" >&2; \
		echo "  cp .env.publish.example $(PUBLISH_ENV_FILE)   # then set the production values" >&2; \
		exit 1; \
	fi
	@if LC_ALL=C grep -q "$$(printf '\r')" "./$(PUBLISH_ENV_FILE)"; then \
		echo "publish-images: $(PUBLISH_ENV_FILE) has CRLF line endings, so every value would carry a trailing carriage return. Convert it to LF." >&2; \
		exit 1; \
	fi
	@# unset first so the file, not the calling shell, answers for every name. `|| exit 1`:
	@# the shell returns non-zero from `.` on a syntax error but continues to the next command.
	@unset $(PUBLISH_ENV_VARS); \
	set -a; . "./$(PUBLISH_ENV_FILE)" || exit 1; set +a; \
	for v in $(PUBLISH_ENV_VARS); do \
		eval "value=\$${$$v+set}"; \
		[ "$$value" = set ] || { \
			echo "publish-images: $(PUBLISH_ENV_FILE) has no line for $$v, so the published bundle would compile in whatever the source defaults to. Copy its line from .env.publish.example and decide the value (blank is a decision)." >&2; \
			exit 1; \
		}; \
	done
	@if [ "$(FORCE)" != "1" ]; then \
		if ! dirty="$$(git status --porcelain --untracked-files=normal)"; then \
			echo "publish-images: 'git status' failed, so the tree cannot be verified clean; refusing." >&2; \
			exit 1; \
		fi; \
		if [ -n "$$dirty" ]; then \
			echo "publish-images: refusing to publish from a dirty tree; commit or stash first (FORCE=1 overrides)." >&2; \
			exit 1; \
		fi; \
		branch="$$(git rev-parse --abbrev-ref HEAD)"; \
		if [ "$$branch" != "main" ]; then \
			echo "publish-images: refusing to publish from '$$branch'; images ship from main (FORCE=1 overrides)." >&2; \
			exit 1; \
		fi; \
		if ! git fetch --quiet origin main; then \
			echo "publish-images: cannot reach origin to check main is current; refusing (FORCE=1 overrides)." >&2; \
			exit 1; \
		fi; \
		head_sha="$$(git rev-parse HEAD)" && fetched_sha="$$(git rev-parse FETCH_HEAD)" || { \
			echo "publish-images: could not resolve HEAD or FETCH_HEAD to compare against origin/main; refusing." >&2; \
			exit 1; \
		}; \
		if [ "$$head_sha" != "$$fetched_sha" ]; then \
			echo "publish-images: local main is not at origin/main; images must match merged code (FORCE=1 overrides)." >&2; \
			exit 1; \
		fi; \
	fi
	@# Outside the FORCE block: FORCE=1 exists for a dirty tree, which has no commit to look up.
	@if [ -z "$$(git status --porcelain --untracked-files=normal)" ]; then \
		sha="$$(git rev-parse HEAD)" || exit 1; \
		green="$$(gh run list -R "$(IMAGE_OWNER)/fermplot" --workflow ci.yml --branch main \
			--commit "$$sha" --status success --json event \
			--jq '[.[] | select(.event == "push" or .event == "workflow_dispatch")] | length')" || { \
			echo "publish-images: could not read the CI runs for $$sha; refusing." >&2; \
			exit 1; \
		}; \
		if [ "$$green" = "0" ]; then \
			green="$$(gh api "repos/$(IMAGE_OWNER)/fermplot/commits/$$sha/statuses" \
				--jq '[.[] | select(.context == "merge train" and .state == "success" and .creator.login == "github-actions[bot]")] | length')" || { \
				echo "publish-images: could not read the commit statuses of $$sha; refusing." >&2; \
				exit 1; \
			}; \
		fi; \
		if [ "$$green" = "0" ]; then \
			echo "publish-images: $$sha has no green CI run on main and no merge train status. Main coalesces runs, and a train's status is on the last commit it landed; publish a main commit that has one." >&2; \
			exit 1; \
		fi; \
	fi
	@# `docker login` records the registry in config.json even when the secret lives in a
	@# credential store, so this detects "never logged in" without prompting.
	@config="$${DOCKER_CONFIG:-$$HOME/.docker}/config.json"; \
	if [ -e "$$config" ] && [ ! -r "$$config" ]; then \
		echo "publish-images: $$config exists but is not readable, so the ghcr.io login cannot be checked." >&2; \
		exit 1; \
	fi; \
	if ! grep -qs '"ghcr\.io"' "$$config"; then \
		echo "publish-images: no ghcr.io entry in $$config; docker has never logged in to ghcr.io. Run:" >&2; \
		echo "  gh auth refresh -s write:packages,read:packages" >&2; \
		echo "  gh auth token | docker login ghcr.io -u $(IMAGE_OWNER) --password-stdin" >&2; \
		exit 1; \
	fi
	@# Docker Desktop's default `docker` driver refuses multi-platform builds. --bootstrap only
	@# proves the instance starts; the driver assertion catches a same-named builder left
	@# behind with the wrong driver, which otherwise fails deep inside the first build.
	@docker buildx inspect $(BUILDX_BUILDER) >/dev/null 2>&1 || \
		docker buildx create --name $(BUILDX_BUILDER) --driver docker-container >/dev/null
	@docker buildx inspect --bootstrap $(BUILDX_BUILDER) >/dev/null
	@if [ "$$(docker buildx inspect $(BUILDX_BUILDER) | awk '$$1 == "Driver:" { print $$2 }')" != "docker-container" ]; then \
		echo "publish-images: builder '$(BUILDX_BUILDER)' is not a docker-container builder; a multi-platform --push would fail mid-build." >&2; \
		echo "  It exists, so it is never re-created. Remove it and re-run: docker buildx rm $(BUILDX_BUILDER)" >&2; \
		exit 1; \
	fi
	@# Sourced again: every recipe line gets a fresh shell. Bare `--build-arg NAME` reads NAME
	@# from the environment and buildx says nothing when it is unset (the ARG default wins).
	@# imagetools reports a tag the registry lacks as "<ref>: not found". Any other failure
	@# refuses: taking an unreachable registry for a missing tag would push over a release.
	@unset $(PUBLISH_ENV_VARS); \
	set -a; . "./$(PUBLISH_ENV_FILE)" || exit 1; set +a; \
	published() { \
		if digest="$$(docker buildx imagetools inspect --format '{{.Manifest.Digest}}' "$$1:$(IMAGE_TAG)" 2>&1)"; then \
			printf '%s\n' "$$digest" | grep -Eqx 'sha256:[0-9a-f]{64}' || { \
				echo "publish-images: the registry answered '$$digest' for $$1:$(IMAGE_TAG), which is not a digest; refusing." >&2; \
				exit 1; \
			}; \
		else \
			case "$$digest" in \
				*": not found"*) digest="" ;; \
				*) echo "publish-images: cannot read $$1:$(IMAGE_TAG) from the registry, so whether it is published is unknown; refusing: $$digest" >&2; exit 1 ;; \
			esac; \
		fi; \
	}; \
	publish() { \
		image="$$1"; \
		shift; \
		published "$$image"; \
		if [ -n "$$digest" ] && [ -n "$(GIT_DIRTY)" ]; then \
			echo "publish-images: $$image:$(IMAGE_TAG) is already published, and a tree that is not clean may build something else under that tag. Commit, then publish the commit." >&2; \
			exit 1; \
		fi; \
		if [ -n "$$digest" ]; then \
			echo "publish-images: $$image:$(IMAGE_TAG) is already published as $$image@$$digest; kept, not rebuilt."; \
			return; \
		fi; \
		docker buildx build --builder $(BUILDX_BUILDER) --platform linux/arm64,linux/amd64 --target runner \
			--tag "$$image:$(IMAGE_TAG)" \
			--label org.opencontainers.image.source=$(REPO_URL) \
			--label org.opencontainers.image.revision=$(GIT_SHA) \
			--cache-from "type=registry,ref=$$image:buildcache" \
			--cache-to "type=registry,ref=$$image:buildcache,mode=max" \
			--push "$$@" || exit 1; \
		published "$$image"; \
		[ -n "$$digest" ] || { echo "publish-images: pushed $$image:$(IMAGE_TAG), but the registry does not have it." >&2; exit 1; }; \
		echo "publish-images: pushed $$image:$(IMAGE_TAG) as $$image@$$digest."; \
	}; \
	publish $(BACKEND_IMAGE) --file docker/backend/Dockerfile ./backend; \
	publish $(FRONTEND_IMAGE) --file docker/frontend/Dockerfile \
		$(foreach v,$(PUBLISH_ENV_VARS),--build-arg $(v) )./frontend
	@# :latest moves only after every image exists: pushing it per build left the host pulling
	@# a new backend against the previous frontend when the frontend build failed. :latest is
	@# what production pulls, so nothing that skipped a guard may claim it.
	@if [ -n "$(GIT_DIRTY)" ] || [ "$(FORCE)" = "1" ]; then \
		echo "publish-images: pushed $(IMAGE_TAG); deliberately NOT moving :latest, because a forced build, or one whose tree could not be verified clean, must not become what the deploy host pulls." >&2; \
		echo "  To move it anyway, per image: docker buildx imagetools create --tag <image>:latest <image>:$(IMAGE_TAG)" >&2; \
	else \
		for image in $(BACKEND_IMAGE) $(FRONTEND_IMAGE); do \
			docker buildx imagetools create --tag $$image:latest $$image:$(IMAGE_TAG) || { \
				echo "publish-images: $$image:latest did not move, and any image before it in backend, frontend order is already at $(IMAGE_TAG); the deploy host would pull a mismatched set. Re-run, or point the moved tags back at the previous release." >&2; \
				exit 1; \
			}; \
		done; \
	fi

# This release rehearsal requires both caller-supplied DSNs; INTEGRATION_ENV defaults
# and blanket test-database pruning must not broaden the invocation's ownership.
ci-retained-restore: backend-env
	cd backend && UV_NO_SYNC=1 uv run python -m app.db.test_database run -- python -m scripts.retained_restore_rehearsal launch $(RETAINED_RESTORE_ARGS)

include make/*.mk
