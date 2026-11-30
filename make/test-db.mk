# Checkout-owned disposable test databases (backend/app/db/test_database.py).
.PHONY: test-db-check test-db-create test-db-reset test-db-migrate test-db-prune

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
