.PHONY: help acceptance ci ci-serial ci-changed test-changed ci-fast ci-benchmark ci-timing-report ci-scale ci-fault-injection backend-env frontend-env ci-backend ci-backend-unit ci-backend-docstyle ci-backend-docs-validate ci-compose ci-frontend ci-frontend-static ci-frontend-test ci-frontend-build ci-docs ci-integration ci-security coverage test-db-check test-db-create test-db-reset test-db-migrate dev-db-rebuild db-inventory db-performance-baseline db-compile-statements db-backup publish-images

help:
	@echo "Local CI targets:"
	@echo "  make ci                    Run the whole local gate (= the GitHub CI workflow) as a"
	@echo "                             parallel lane graph (scripts/ci_gate.py): backend unit+style+docs,"
	@echo "                             frontend static/test/build, Sphinx, integration, security"
	@echo "  make ci-serial             The same lanes one after another (diagnosis, small machines)"
	@echo "  make ci-changed BASE_REF=origin/main  Run only diff-owned lanes (fail-open)"
	@echo "  make test-changed BASE_REF=origin/main  Inner loop: only tests the diff (incl. uncommitted)"
	@echo "                             can affect, via import graphs; unknown inputs run the owning lane"
	@echo "  make ci-fast               The no-services subset of ci (skips integration + security)"
	@echo "  make ci-backend            Run backend unit/style/doc validation"
	@echo "  make ci-backend-unit       Run backend non-integration tests"
	@echo "  make ci-backend-docstyle   Run backend ruff checks"
	@echo "  make ci-backend-docs-validate Validate model docstrings"
	@echo "  make ci-compose            Validate the production API/worker service and DB budget"
	@echo "  make ci-frontend           Run frontend build-arg guard, lint/typecheck/tests/build"
	@echo "  make ci-frontend-static    Just the build-arg guard, lint and typecheck"
	@echo "  make ci-frontend-test      Just Vitest (CI_VITEST_WORKERS=4)"
	@echo "  make ci-frontend-build     Just the production build"
	@echo "  make ci-docs               Build Sphinx docs"
	@echo "  make ci-integration        Run Postgres-backed backend checks (needs the compose db on 5532;"
	@echo "                             TEST_DATABASE_URL / TEST_MIGRATION_DATABASE_URL default to it)"
	@echo "  make ci-security           Run backend dependency audit"
	@echo "  make ci-scale              Run production-sized Postgres scale scenarios (marker: scale);"
	@echo "                             not part of ci, run before releases and after data-path changes"
	@echo "  make ci-fault-injection    Run the process-level ingestion fault suite serially;"
	@echo "                             these tests also run as part of ci-integration"
	@echo "  make ci-benchmark RUNS=5   Time RUNS warm full gates (LABEL=cold clears caches first)"
	@echo "  make ci-timing-report      Summarise .ci-timings/lanes.ndjson (p50/p95 per lane)"
	@echo "  make coverage              Run backend unit + integration coverage and write HTML"
	@echo "  make acceptance            Run guarded local acceptance twice"
	@echo "  make test-db-check         Validate explicit disposable test DSNs"
	@echo "  make test-db-create        Create the validated test database"
	@echo "  make test-db-reset         Recreate only the validated test database"
	@echo "  make test-db-migrate       Migrate only the validated test database"
	@echo "  make dev-db-rebuild        Recreate and seed the validated local development database"
	@echo "  make db-inventory          Read-only development database inventory"
	@echo "  make db-performance-baseline  Redacted read-only storage/query/connection report"
	@echo "  make db-compile-statements Print the four baseline query shapes as placeholder SQL"
	@echo "                             COMPILE_ARGS='--shape dense-run --script explain' emits a psql script"
	@echo "  make db-backup             Back up DATABASE_URL without changing it"
	@echo "Release targets:"
	@echo "  make publish-images        Build and push multi-arch GHCR images from this machine"
	@echo "                             Needs .env.publish for the frontend's NEXT_PUBLIC_* values:"
	@echo "                               cp .env.publish.example .env.publish"
	@echo "                             One-time login for the push credential:"
	@echo "                               gh auth refresh -s write:packages,read:packages"
	@echo "                               gh auth token | docker login ghcr.io -u $(IMAGE_OWNER) --password-stdin"

# The whole gate: the same lanes ci.yml runs, scheduled as a dependency graph by
# scripts/ci_gate.py (one dependency sync per ecosystem, cheap checks first,
# independent lanes concurrent within a CPU budget, grouped logs, per-lane
# timings). Each lane is still a plain target below, runnable alone.
#
# The unit lane must never see TEST_DATABASE_URL: backend/tests/conftest.py
# decides at import time whether a session is an integration session by looking
# for it, which is why ci-backend-unit strips the pair with `env -u`.
CI_GATE_ARGS ?=
ci:
	python3 scripts/ci_gate.py $(CI_GATE_ARGS) ci

# The same lanes one after another, unit tests first and the integration lane
# last, for diagnosis or a machine too small for the graph.
ci-serial: ci-backend ci-compose ci-frontend ci-docs ci-integration ci-security

BASE_REF ?= origin/main
ci-changed:
	@targets="$$(python3 scripts/ci_changed.py --base-ref "$(BASE_REF)" --format targets)"; \
	if [ -z "$$targets" ]; then \
		echo "No CI lane owns this documentation-only diff."; \
	else \
		python3 scripts/ci_gate.py $(CI_GATE_ARGS) $$targets; \
	fi

# The inner loop (scripts/test_changed.py): impact-selected tests for the diff
# against BASE_REF including uncommitted work. Never merge evidence; `make ci` is.
test-changed:
	python3 scripts/test_changed.py --base-ref "$(BASE_REF)"

# What `ci` was before the integration and security lanes joined it: everything
# that runs without a database or the network.
ci-fast:
	python3 scripts/ci_gate.py $(CI_GATE_ARGS) ci-fast

# Repeated, machine-readable timings of the full gate (scripts/ci_timing.py). Each
# run appends one record per lane and one for `ci` itself to .ci-timings/lanes.ndjson.
# LABEL=cold removes the disposable caches (frontend .next and TypeScript incremental
# state, the backend virtualenv) before every run so cold and warm samples are never
# mixed. Test databases are always guarded: nothing here can point at a product DB.
RUNS ?= 5
LABEL ?= warm
ci-benchmark:
	@for i in $$(seq 1 $(RUNS)); do \
		echo "== ci-benchmark $(LABEL) run $$i/$(RUNS)"; \
		if [ "$(LABEL)" = "cold" ]; then rm -rf frontend/.next frontend/tsconfig.tsbuildinfo backend/.venv; fi; \
		CI_TIMING_LABEL=$(LABEL) python3 scripts/ci_timing.py run --lane ci -- $(MAKE) ci || exit 1; \
	done
	python3 scripts/ci_timing.py report --label $(LABEL)

ci-timing-report:
	python3 scripts/ci_timing.py report

acceptance:
	@echo "Requires Bun plus explicit TEST_DATABASE_URL and TEST_MIGRATION_DATABASE_URL."
	$(BACKEND_SYNC)
	$(FRONTEND_INSTALL)
	cd backend && UV_NO_SYNC=1 uv run python -m scripts.run_acceptance

# One backend environment for every lane: the union of the runtime, test, docs
# and lint groups. The old per-lane syncs (`--group test`, then `--no-dev`, then
# `--group docs`) installed and uninstalled dozens of packages between adjacent
# targets and made lanes unsafe to run concurrently. scripts/ci_gate.py runs the
# env lanes first and then sets CI_ENV_READY=1, under which the lane targets skip
# their own sync; run alone, each lane still syncs the union so it is complete.
BACKEND_GROUPS := --group test --group docs --group lint
ifeq ($(CI_ENV_READY),1)
BACKEND_SYNC := true
FRONTEND_INSTALL := true
else
BACKEND_SYNC := cd backend && uv sync --locked --no-dev $(BACKEND_GROUPS)
FRONTEND_INSTALL := cd frontend && bun install --frozen-lockfile
endif

backend-env:
	cd backend && uv sync --locked --no-dev $(BACKEND_GROUPS)

frontend-env:
	cd frontend && bun install --frozen-lockfile

ci-backend: ci-backend-unit ci-backend-docstyle ci-backend-docs-validate

# `env -u` strips the integration DSNs so a shell that exported them for
# ci-integration cannot silently switch this lane into integration mode (that
# is what the CI workflow's step ordering protects against).
#
# Four worksteal workers measured 44 s -> 16 s on the 12-core reference host with
# the same 1,535 cases; the hosted runner keeps its own count in ci.yml.
CI_UNIT_WORKERS ?= 4
UNIT_PYTEST_ARGS := -n $(CI_UNIT_WORKERS) --dist=worksteal
ci-backend-unit:
	$(BACKEND_SYNC)
	cd backend && env -u TEST_DATABASE_URL -u TEST_MIGRATION_DATABASE_URL UV_NO_SYNC=1 uv run pytest $(UNIT_PYTEST_ARGS) tests -m "not integration"

# ruff comes from the locked `lint` group rather than `uvx`, so the version the
# gate enforces cannot drift independently of uv.lock.
ci-backend-docstyle:
	$(BACKEND_SYNC)
	cd backend && UV_NO_SYNC=1 uv run ruff check app/

ci-backend-docs-validate:
	$(BACKEND_SYNC)
	cd backend && UV_NO_SYNC=1 uv run python -m scripts.validate_model_docstrings

ci-compose:
	python3 scripts/check-worker-compose.py

# Build through Node, not `bun run build`, to match docker/frontend/Dockerfile.
# CI_VITEST_WORKERS is read by frontend/vitest.config.ts (default 4 on the
# reference host; the hosted runner pins 2 in ci.yml).
# CI_STATIC_CHECKED=1 lets next.config.ts skip Next's own ESLint/TypeScript pass
# (the same analysis ci-frontend-static just ran). Only scripts/ci_gate.py sets
# it, and only for a build whose static lane passed; `make ci-frontend-build`
# alone keeps Next's checks on.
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

ci-frontend-build:
	$(FRONTEND_INSTALL)
	cd frontend && node node_modules/next/dist/bin/next build

ci-docs:
	$(BACKEND_SYNC)
	cd backend/docs/sphinx && UV_NO_SYNC=1 uv run --project ../.. python generate_diagram.py
	cd backend/docs/sphinx && UV_NO_SYNC=1 uv run --project ../.. make html
	test -f backend/docs/sphinx/_build/html/index.html
	test -f backend/docs/sphinx/_build/html/database/models.html
	test -f backend/docs/sphinx/_build/html/database/index.html
	test -f backend/docs/sphinx/_build/html/_static/schema-diagram.png

# Defaults point at the compose database (`docker compose -f docker-compose.dev.yml
# up -d db`, published on 5532); override both to use another one. `?=` so an
# exported pair wins, and the two are kept in lockstep by naming the second from
# the first. app.db.test_database refuses anything that is not a test-named
# database, so the default cannot reach the development data.
#
# The lane starts from a dropped-and-recreated test database, the way the
# workflow's service container starts empty; every pytest worker then migrates
# its own private template from the frozen baseline through every appended
# revision (backend/tests/conftest.py), so nothing trusts what a previous run
# left behind and no separate up-front migration is needed. The target is
# disposable by definition (test-named, validated).
TEST_DATABASE_URL ?= postgresql+psycopg://fermplot:fermplot@localhost:5532/fermplot_test
TEST_MIGRATION_DATABASE_URL ?= $(TEST_DATABASE_URL)
export TEST_DATABASE_URL TEST_MIGRATION_DATABASE_URL
# Same shape as the workflow's "Export integration database environment" step:
# the application URLs alias the test one, and the two tightest limits are
# raised so the suite's deliberately bursty upload/verify cases do not 429.
INTEGRATION_ENV := DATABASE_URL="$(TEST_DATABASE_URL)" MIGRATION_DATABASE_URL="$(TEST_MIGRATION_DATABASE_URL)" RATE_LIMIT_UPLOAD=100/minute RATE_LIMIT_VERIFY=100/minute UV_NO_SYNC=1
# Measured on the 12-core reference host once the scale case left the lane:
# 4 workers 49 s, 6 workers 45 s, 8 workers 44 s (two load-balanced workers ran
# 239 s with it). The plateau is the compose database: Docker Desktop's VM has
# two CPUs here and Postgres saturates them, so more pytest workers only queue.
# Each worker owns a working database and a migrated template; a smaller machine
# can drop this: `make ci-integration CI_INTEGRATION_WORKERS=2`. The hosted
# runner keeps its own count in ci.yml.
CI_INTEGRATION_WORKERS ?= 6
INTEGRATION_PYTEST_ARGS := -n $(CI_INTEGRATION_WORKERS) --dist=worksteal --durations=20

# Scale-marked cases (production-sized data volume) run under ci-scale, not here:
# one of them alone took ~200 s and set the whole lane's critical path. The
# semantic contract each one proves is also covered by a small deterministic case
# in this lane (docs/testing-ci-speed-plan.md, Phase 1).
ci-integration: test-db-check
	$(BACKEND_SYNC)
	cd backend && UV_NO_SYNC=1 uv run python -m app.db.test_database reset
	cd backend && $(INTEGRATION_ENV) uv run python -m app.db.test_database run -- uv run pytest $(INTEGRATION_PYTEST_ARGS) tests -m "integration and not scale"

ci-fault-injection: test-db-check
	$(BACKEND_SYNC)
	cd backend && UV_NO_SYNC=1 uv run python -m app.db.test_database reset
	cd backend && $(INTEGRATION_ENV) uv run python -m app.db.test_database run -- uv run pytest -n 1 --durations=0 tests/test_ingestion_worker_fault_injection.py -m "integration and fault_injection"

ci-scale: test-db-check
	$(BACKEND_SYNC)
	cd backend && UV_NO_SYNC=1 uv run python -m app.db.test_database reset
	cd backend && $(INTEGRATION_ENV) uv run python -m app.db.test_database run -- uv run pytest -n 1 --durations=0 tests -m "integration and scale"

# Coverage is useful engineering evidence, but tracing every test and rendering HTML
# are not merge-gate correctness checks. Keep the report explicit so routine local and
# hosted gates pay only for the assertions they enforce.
coverage: test-db-check
	$(BACKEND_SYNC)
	cd backend && UV_NO_SYNC=1 uv run coverage erase
	cd backend && env -u TEST_DATABASE_URL -u TEST_MIGRATION_DATABASE_URL UV_NO_SYNC=1 uv run pytest --cov=app --cov-report= tests -m "not integration"
	cd backend && UV_NO_SYNC=1 uv run python -m app.db.test_database reset
	cd backend && $(INTEGRATION_ENV) uv run python -m app.db.test_database run -- uv run pytest $(INTEGRATION_PYTEST_ARGS) --cov=app --cov-append --cov-report=term-missing --cov-report=html tests -m "integration and not scale"

# UV_NO_SYNC: `uv run` would otherwise re-sync the default (dev) groups here,
# ahead of the lane's explicit sync.
test-db-check:
	cd backend && UV_NO_SYNC=1 uv run python -m app.db.test_database check

test-db-create:
	cd backend && uv run python -m app.db.test_database create

test-db-reset:
	cd backend && uv run python -m app.db.test_database reset

test-db-migrate:
	cd backend && uv run python -m app.db.test_database run -- uv run alembic upgrade head

dev-db-rebuild:
	cd backend && uv run python -m app.db.development_database rebuild

db-inventory:
	cd backend && uv run python -m app.db.operator_database inventory

BASELINE_ARGS ?=
db-performance-baseline:
	cd backend && uv run python -m app.db.operator_database performance-baseline $(BASELINE_ARGS)

# Compiles the endpoint statements the performance records plan; it never connects,
# so no DATABASE_URL is needed and no identifier or bound value can reach the output.
COMPILE_ARGS ?=
db-compile-statements:
	cd backend && uv run python -m scripts.performance.compile_statements $(COMPILE_ARGS)

db-backup:
	cd backend && uv run python -m app.db.operator_database backup

# Mirrors the workflow's "Audit dependencies" step, including its guard: an
# export that produced (almost) nothing would make pip-audit pass vacuously.
# pip-audit runs on the backend's own interpreter version: left to itself uvx
# picks the newest Python on the machine, which may be one the tool cannot
# bootstrap on yet.
ci-security:
	cd backend && uv export --locked --no-dev --no-emit-project -o /tmp/fermplot-redesign-requirements.txt
	@count=$$(grep -cve '^\s*#' -e '^\s*$$' /tmp/fermplot-redesign-requirements.txt || true); \
	if [ "$$count" -lt 5 ]; then echo "uv export produced only $$count non-trivial lines; expected production dependencies" >&2; head -20 /tmp/fermplot-redesign-requirements.txt; exit 1; fi
	uvx --python "$$(cat backend/.python-version)" pip-audit -r /tmp/fermplot-redesign-requirements.txt

# Images are published from a workstation so that merging to main never spends the
# shared GitHub Actions minute cap; .github/workflows/docker-build.yml is kept only
# for version tags and manual dispatch. Multi-arch because the deploy host is an
# arm64 Graviton box while developers run both architectures — the emulated leg is
# what makes this too expensive to run per merge in CI.
IMAGE_OWNER ?= sophieships
GIT_SHA := $(shell git rev-parse --short HEAD 2>/dev/null)
# A failing `git status` must not read as "clean". Piping it would hand this the pipe's
# exit status (always 0), so the result is spelled out instead. Under FORCE=1 this
# parse-time value is the only dirty signal, because the in-recipe check is skipped.
GIT_DIRTY := $(shell s="$$(git status --porcelain --untracked-files=normal 2>/dev/null)" || echo unknown; [ -z "$$s" ] || echo dirty)
# Plain `=`, deliberately not `?=`: IMAGE_TAG is already an environment variable in
# this repo (.env.example, docker-compose.base.yml, docker/README.md), so `?=` would
# silently publish under whatever tag the local compose stack last exported. A
# command-line `make publish-images IMAGE_TAG=...` still overrides. The -dirty and
# -unknown suffixes keep a FORCE=1 publish from claiming to be a commit it is not.
IMAGE_TAG = sha-$(GIT_SHA)$(if $(GIT_DIRTY),-$(GIT_DIRTY))
# `:=`, not `?=`: BUILDX_BUILDER is a documented buildx environment variable, so `?=`
# would silently hand this target whatever builder a developer's shell exports —
# including `default`, which cannot build multi-platform at all.
BUILDX_BUILDER := fermplot-multiarch
# Next compiles every NEXT_PUBLIC_* value into the client bundle at build time, so a
# publish has to pass them as build args - nothing the deploy host sets afterwards can
# reach built client code (#491). They come from .env.publish (repo-relative), which
# the recipe *sources into its own shell* rather than pulling in with make's
# `-include`. An include is Makefile-wide and takes precedence over the assignments
# above it, so one stray IMAGE_TAG or IMAGE_OWNER line in that file - a plausible slip,
# since .env.prod.example carries an IMAGE_TAG line - would silently redirect what gets
# pushed and where. Sourcing also keeps a `#` inside a value and drops trailing
# whitespace, both of which make gets wrong in a way no reader would see.
#
# PUBLISH_ENV_VARS is the single list: the --build-arg flags below are generated from
# it, and scripts/check-next-public-args.sh checks it against what frontend/src reads,
# the builder-stage ARGs, and .env.publish.example. A hand-written second list would
# be the drift this guards against. The file has to carry a line for every name -
# blank is a decision, absence is an oversight, and only the file may decide, so the
# names are unset before it is sourced or an exported NEXT_PUBLIC_* from the operator
# shell (.env.example carries a line for all five) would answer for it.
PUBLISH_ENV_FILE ?= .env.publish
PUBLISH_ENV_VARS := NEXT_PUBLIC_API_URL NEXT_PUBLIC_AUTH_MODE NEXT_PUBLIC_DOCS_URL \
	NEXT_PUBLIC_SHOW_PLANNED_SURFACES NEXT_PUBLIC_WORKSPACE_ENFORCEMENT_ENABLED
REPO_URL := https://github.com/$(IMAGE_OWNER)/fermplot-redesign
BACKEND_IMAGE := ghcr.io/$(IMAGE_OWNER)/fermplot-backend
FRONTEND_IMAGE := ghcr.io/$(IMAGE_OWNER)/fermplot-frontend

# Context, Dockerfile and target mirror docker-build.yml, but only this path passes the
# NEXT_PUBLIC_* build args, so a frontend image built by that workflow carries the
# in-app defaults. It is a manual fallback for version tags; deploys come from here.
# Add a --build-arg here alongside any new ARG in docker/{backend,frontend}/Dockerfile,
# or the published image silently misses it. For a NEXT_PUBLIC_* name that means adding
# it to PUBLISH_ENV_VARS above, which scripts/check-next-public-args.sh keeps matched to
# the Dockerfile and .env.publish.example; nothing enforces it for any other ARG.
# A registry cache export failure is only a buildx WARNING and leaves the build green,
# so if a publish suddenly takes twenty minutes, check write access to :buildcache.
publish-images:
	@# An empty $$(git rev-parse) would expand to the tag "sha-", which is a valid
	@# Docker tag, so buildx would happily push a mutable garbage pointer.
	@if [ -z "$(GIT_SHA)" ]; then \
		echo "publish-images: cannot resolve HEAD; refusing to publish an image tagged 'sha-'." >&2; \
		exit 1; \
	fi
	@# -r, not -f: an unreadable file makes `.` fail with a message nobody reads as
	@# "the bundle shipped defaults", so refuse here with the fix instead.
	@if [ ! -r "./$(PUBLISH_ENV_FILE)" ]; then \
		echo "publish-images: cannot read $(PUBLISH_ENV_FILE), so every NEXT_PUBLIC_* build arg below would be blank and the image would ship the in-app defaults. Run:" >&2; \
		echo "  cp .env.publish.example $(PUBLISH_ENV_FILE)   # then set the production values" >&2; \
		exit 1; \
	fi
	@# A CR inside a value is invisible in the build log and matches nothing: the
	@# readers compare against exact strings like "true".
	@if LC_ALL=C grep -q "$$(printf '\r')" "./$(PUBLISH_ENV_FILE)"; then \
		echo "publish-images: $(PUBLISH_ENV_FILE) has CRLF line endings, so every value would carry a trailing carriage return. Convert it to LF." >&2; \
		exit 1; \
	fi
	@# Checked here rather than at the frontend build below, so a file missing a name
	@# costs nothing instead of failing after the backend image has been pushed. The
	@# unset is what makes this a test of the file rather than of whatever the calling
	@# shell exports, and `|| exit 1` is what makes a syntax error in the file stop the
	@# publish: the shell returns non-zero from `.` but carries on to the next command.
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
	@# `docker login` records the registry in config.json even when the secret itself
	@# lives in a credential store, so this detects "never logged in" without prompting.
	@# It deliberately proves nothing about the credential still being usable: an expired
	@# token still 403s at push time, which is not a contradiction of this check.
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
	@# Docker Desktop's default `docker` driver refuses multi-platform builds unless the
	@# containerd image store is enabled, so use a dedicated docker-container builder
	@# rather than depending on that setting. --bootstrap proves only that the instance
	@# starts; the driver assertion is what catches a same-named builder left behind with
	@# the wrong driver, which otherwise fails deep inside the first build.
	@docker buildx inspect $(BUILDX_BUILDER) >/dev/null 2>&1 || \
		docker buildx create --name $(BUILDX_BUILDER) --driver docker-container >/dev/null
	@docker buildx inspect --bootstrap $(BUILDX_BUILDER) >/dev/null
	@if [ "$$(docker buildx inspect $(BUILDX_BUILDER) | awk '$$1 == "Driver:" { print $$2 }')" != "docker-container" ]; then \
		echo "publish-images: builder '$(BUILDX_BUILDER)' is not a docker-container builder; a multi-platform --push would fail mid-build." >&2; \
		echo "  It exists, so it is never re-created. Remove it and re-run: docker buildx rm $(BUILDX_BUILDER)" >&2; \
		exit 1; \
	fi
	docker buildx build --builder $(BUILDX_BUILDER) --platform linux/arm64,linux/amd64 \
		--file docker/backend/Dockerfile --target runner \
		--tag $(BACKEND_IMAGE):$(IMAGE_TAG) \
		--label org.opencontainers.image.source=$(REPO_URL) \
		--label org.opencontainers.image.revision=$(GIT_SHA) \
		--cache-from type=registry,ref=$(BACKEND_IMAGE):buildcache \
		--cache-to type=registry,ref=$(BACKEND_IMAGE):buildcache,mode=max \
		--push ./backend
	@# Sourced again because every recipe line gets a fresh shell, and unset first for
	@# the same reason as above. The values are exported into this one and read back by
	@# the bare `--build-arg NAME` form, which takes NAME from the environment: nothing
	@# has to be re-quoted on its way through make, and a build arg cannot be paired
	@# with the wrong variable because there is no right-hand side to get wrong. The
	@# flip side is that buildx says nothing when a name is unset - it just uses the
	@# ARG default - so the sourcing line is load-bearing and the guard asserts it.
	unset $(PUBLISH_ENV_VARS); \
	set -a; . "./$(PUBLISH_ENV_FILE)" || exit 1; set +a; \
	docker buildx build --builder $(BUILDX_BUILDER) --platform linux/arm64,linux/amd64 \
		--file docker/frontend/Dockerfile --target runner \
		$(foreach v,$(PUBLISH_ENV_VARS),--build-arg $(v) )\
		--tag $(FRONTEND_IMAGE):$(IMAGE_TAG) \
		--label org.opencontainers.image.source=$(REPO_URL) \
		--label org.opencontainers.image.revision=$(GIT_SHA) \
		--cache-from type=registry,ref=$(FRONTEND_IMAGE):buildcache \
		--cache-to type=registry,ref=$(FRONTEND_IMAGE):buildcache,mode=max \
		--push ./frontend
	@# Move :latest only after both images exist. Pushing it from each build meant a failed
	@# frontend build left the host pulling a new backend against the previous frontend,
	@# with make reporting failure and no hint that half the release shipped. These are
	@# manifest-only copies of an already-pushed tag, not rebuilds, so the window narrows
	@# to one registry call — no registry updates two tags atomically, so it does not close.
	@# :latest is what production pulls, so nothing that skipped a guard may claim it.
	@if [ -n "$(GIT_DIRTY)" ] || [ "$(FORCE)" = "1" ]; then \
		echo "publish-images: pushed $(IMAGE_TAG); deliberately NOT moving :latest, because a forced build, or one whose tree could not be verified clean, must not become what the deploy host pulls." >&2; \
		echo "  To move it anyway, per image: docker buildx imagetools create --tag <image>:latest <image>:$(IMAGE_TAG)" >&2; \
	else \
		docker buildx imagetools create --tag $(BACKEND_IMAGE):latest $(BACKEND_IMAGE):$(IMAGE_TAG) || exit 1; \
		if ! docker buildx imagetools create --tag $(FRONTEND_IMAGE):latest $(FRONTEND_IMAGE):$(IMAGE_TAG); then \
			echo "publish-images: frontend :latest did not move, but backend :latest is already at $(IMAGE_TAG); the deploy host would pull a mismatched pair. Re-run, or point the backend tag back at the previous release." >&2; \
			exit 1; \
		fi; \
	fi
