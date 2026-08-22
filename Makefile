.PHONY: help acceptance ci ci-backend ci-backend-unit ci-backend-docstyle ci-backend-docs-validate ci-frontend ci-docs ci-integration ci-security test-db-check test-db-create test-db-reset test-db-migrate dev-db-rebuild db-inventory db-backup publish-images

help:
	@echo "Local CI targets:"
	@echo "  make ci                    Run local CI without services"
	@echo "  make ci-backend            Run backend unit/style/doc validation"
	@echo "  make ci-backend-unit       Run backend non-integration tests"
	@echo "  make ci-backend-docstyle   Run backend ruff checks"
	@echo "  make ci-backend-docs-validate Validate model docstrings"
	@echo "  make ci-frontend           Run frontend lint/typecheck/tests/build"
	@echo "  make ci-docs               Build Sphinx docs"
	@echo "  make ci-integration        Run Postgres-backed backend checks"
	@echo "  make ci-security           Run backend dependency audit"
	@echo "  make acceptance            Run guarded local acceptance twice"
	@echo "  make test-db-check         Validate explicit disposable test DSNs"
	@echo "  make test-db-create        Create the validated test database"
	@echo "  make test-db-reset         Recreate only the validated test database"
	@echo "  make test-db-migrate       Migrate only the validated test database"
	@echo "  make dev-db-rebuild        Recreate and seed the validated local development database"
	@echo "  make db-inventory          Read-only development database inventory"
	@echo "  make db-backup             Back up DATABASE_URL without changing it"
	@echo "Release targets:"
	@echo "  make publish-images        Build and push multi-arch GHCR images from this machine"
	@echo "                             One-time login for the push credential:"
	@echo "                               gh auth refresh -s write:packages,read:packages"
	@echo "                               gh auth token | docker login ghcr.io -u sophieships --password-stdin"

ci: ci-backend ci-frontend ci-docs

acceptance:
	@echo "Requires Bun plus explicit TEST_DATABASE_URL and TEST_MIGRATION_DATABASE_URL."
	cd backend && uv sync --locked --no-dev --group test
	cd frontend && bun install --frozen-lockfile
	cd backend && UV_NO_SYNC=1 uv run python -m scripts.run_acceptance

ci-backend: ci-backend-unit ci-backend-docstyle ci-backend-docs-validate

ci-backend-unit:
	cd backend && uv sync --locked --no-dev --group test
	cd backend && UV_NO_SYNC=1 uv run pytest --cov=app --cov-report=term-missing --cov-report=html tests -m "not integration"

ci-backend-docstyle:
	cd backend && uvx ruff check app/

ci-backend-docs-validate:
	cd backend && uv sync --locked --no-dev
	cd backend && UV_NO_SYNC=1 uv run python -c "import inspect, sys; from app.models import domain, base; errors=[]; min_len=50; [errors.append(f'{name}: Missing docstring') if not (doc := obj.__doc__) else errors.append(f'{name}: Docstring too short ({len(doc.strip())} chars, min {min_len})') if len(doc.strip()) < min_len else None for module in [domain, base] for name, obj in inspect.getmembers(module) if inspect.isclass(obj) and hasattr(obj, '__tablename__')]; print('\\n'.join(errors) if errors else 'All models have adequate docstrings'); sys.exit(1 if errors else 0)"

# Build through Node, not `bun run build`, to match docker/frontend/Dockerfile.
ci-frontend:
	cd frontend && bun install --frozen-lockfile
	cd frontend && bun run lint
	cd frontend && bun run typecheck
	cd frontend && bun run test:run
	cd frontend && node node_modules/next/dist/bin/next build

ci-docs:
	cd backend && uv sync --locked --no-dev --group docs
	cd backend/docs/sphinx && uv run --project ../.. python generate_diagram.py
	cd backend/docs/sphinx && uv run --project ../.. make html
	test -f backend/docs/sphinx/_build/html/index.html
	test -f backend/docs/sphinx/_build/html/database/models.html
	test -f backend/docs/sphinx/_build/html/database/index.html
	test -f backend/docs/sphinx/_build/html/_static/schema-diagram.png

ci-integration:
	cd backend && uv sync --locked --no-dev --group test
	cd backend && UV_NO_SYNC=1 uv run python -m app.db.test_database run -- uv run pytest --cov=app --cov-report=term-missing --cov-report=html --cov-append tests -m integration

test-db-check:
	cd backend && uv run python -m app.db.test_database check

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

db-backup:
	cd backend && uv run python -m app.db.operator_database backup

ci-security:
	cd backend && uv export --locked --no-dev --no-emit-project -o /tmp/fermplot-redesign-requirements.txt
	uvx pip-audit -r /tmp/fermplot-redesign-requirements.txt

# Images are built and pushed from a workstation, never from GitHub Actions, so a
# ~30-merge run cannot burn the shared Actions minute cap (see .github/workflows/
# docker-build.yml, which is now a manual fallback only). This Mac is arm64 and its
# default buildx builder also offers linux/amd64, so one command covers both the
# arm64 deploy host and amd64 developers.
IMAGE_OWNER ?= sophieships
IMAGE_TAG ?= sha-$(shell git rev-parse --short HEAD)
BUILDX_BUILDER ?= fermplot-multiarch
BACKEND_IMAGE := ghcr.io/$(IMAGE_OWNER)/fermplot-backend
FRONTEND_IMAGE := ghcr.io/$(IMAGE_OWNER)/fermplot-frontend

# Context/file/target mirror docker-build.yml so the fallback workflow and this
# target produce the same images. That workflow passes no build args, and
# docker/frontend/Dockerfile declares no ARG, so nothing is forwarded here yet;
# when the Dockerfile grows NEXT_PUBLIC_* args they must be added explicitly.
publish-images:
	@if [ "$(FORCE)" != "1" ]; then \
		if [ -n "$$(git status --porcelain)" ]; then \
			echo "publish-images: refusing to publish from a dirty tree; commit or stash first (FORCE=1 overrides)." >&2; \
			exit 1; \
		fi; \
		if [ "$$(git rev-parse --abbrev-ref HEAD)" != "main" ]; then \
			echo "publish-images: refusing to publish from '$$(git rev-parse --abbrev-ref HEAD)'; images ship from main (FORCE=1 overrides)." >&2; \
			exit 1; \
		fi; \
	fi
	@# `docker login` records the registry in config.json even when the secret itself
	@# lives in a credential store, so this catches "never logged in" without prompting.
	@if ! grep -qs '"ghcr\.io"' "$$HOME/.docker/config.json"; then \
		echo "publish-images: docker is not logged in to ghcr.io. Run:" >&2; \
		echo "  gh auth refresh -s write:packages,read:packages" >&2; \
		echo "  gh auth token | docker login ghcr.io -u sophieships --password-stdin" >&2; \
		exit 1; \
	fi
	@# The default `docker` driver refuses multi-platform builds; a docker-container
	@# builder does them via QEMU. Created once per machine, reused after.
	@docker buildx inspect $(BUILDX_BUILDER) >/dev/null 2>&1 || \
		docker buildx create --name $(BUILDX_BUILDER) --driver docker-container >/dev/null
	docker buildx build --builder $(BUILDX_BUILDER) --platform linux/arm64,linux/amd64 \
		--file docker/backend/Dockerfile --target runner \
		--tag $(BACKEND_IMAGE):latest --tag $(BACKEND_IMAGE):$(IMAGE_TAG) \
		--cache-from type=registry,ref=$(BACKEND_IMAGE):buildcache \
		--cache-to type=registry,ref=$(BACKEND_IMAGE):buildcache,mode=max \
		--push ./backend
	docker buildx build --builder $(BUILDX_BUILDER) --platform linux/arm64,linux/amd64 \
		--file docker/frontend/Dockerfile --target runner \
		--tag $(FRONTEND_IMAGE):latest --tag $(FRONTEND_IMAGE):$(IMAGE_TAG) \
		--cache-from type=registry,ref=$(FRONTEND_IMAGE):buildcache \
		--cache-to type=registry,ref=$(FRONTEND_IMAGE):buildcache,mode=max \
		--push ./frontend
