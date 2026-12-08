.PHONY: dev-db-rebuild db-inventory db-worker-diagnostics stuck-states db-performance-baseline db-compile-statements db-backup canonical-unit-rollout pilot-catalogue scientific-readiness retained-storage retained-reconcile

dev-db-rebuild:
	cd backend && uv run python -m app.db.development_database rebuild

db-inventory:
	cd backend && uv run python -m app.db.operator_database inventory

WORKER_DIAGNOSTIC_ARGS ?=
db-worker-diagnostics:
	cd backend && uv run python -m app.db.operator_database worker-diagnostics $(WORKER_DIAGNOSTIC_ARGS)

STUCK_ARGS ?=
stuck-states:
	cd backend && uv run python -m app.db.stuck_states $(STUCK_ARGS)

BASELINE_ARGS ?=
db-performance-baseline:
	cd backend && uv run python -m app.db.operator_database performance-baseline $(BASELINE_ARGS)

COMPILE_ARGS ?=
db-compile-statements:
	cd backend && uv run python -m scripts.performance.compile_statements $(COMPILE_ARGS)

db-backup:
	cd backend && uv run python -m app.db.operator_database backup

canonical-unit-rollout: backend-env
	cd backend && UV_NO_SYNC=1 uv run python -m app.db.adopt_canonical_units $(ROLLOUT_ARGS)

pilot-catalogue: backend-env
	cd backend && UV_NO_SYNC=1 uv run python -m app.db.pilot_catalogue $(CATALOGUE_ARGS)

scientific-readiness: backend-env
	cd backend && UV_NO_SYNC=1 uv run python -m app.db.scientific_readiness $(READINESS_ARGS)

retained-storage: backend-env
	cd backend && UV_NO_SYNC=1 uv run python -m app.db.retained_storage $(STORAGE_ARGS)

retained-reconcile: backend-env
	cd backend && UV_NO_SYNC=1 uv run python -m app.db.retained_reconcile $(RECONCILE_ARGS)
