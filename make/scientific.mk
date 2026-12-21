.PHONY: ci-scientific ci-scientific-case ci-scientific-unit ci-scientific-versions ci-scientific-candidate-verify ci-gf07

SCIENTIFIC_REGRESSION_OUTPUT ?= $(CURDIR)/.scientific-regression
export SCIENTIFIC_REGRESSION_OUTPUT
ifeq ($(origin SCIENTIFIC_REGRESSION_INVOCATION), undefined)
SCIENTIFIC_REGRESSION_INVOCATION := $(shell python3 -c 'import uuid; print(uuid.uuid4().hex)')
endif
export SCIENTIFIC_REGRESSION_INVOCATION
SCIENTIFIC_PYTEST_ARGS ?=

ci-gf07:
	cd backend && env -u DATABASE_URL -u MIGRATION_DATABASE_URL -u TEST_DATABASE_URL -u TEST_MIGRATION_DATABASE_URL \
		uv run --locked --no-dev --group test python -m scripts.gf07

ci-scientific-unit:
	$(BACKEND_SYNC)
	cd backend && env -u TEST_DATABASE_URL -u TEST_MIGRATION_DATABASE_URL UV_NO_SYNC=1 uv run pytest $(UNIT_PYTEST_ARGS) @tests/scientific-unit.args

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
