.PHONY: dev-db-rebuild db-inventory db-worker-diagnostics stuck-states release-pid-namespace db-performance-baseline db-compile-statements db-backup canonical-unit-rollout pilot-catalogue scientific-readiness retained-storage retained-reconcile retained-backup retained-restore retained-linux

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

PID_NAMESPACE_INODE ?=
release-pid-namespace:
	cd backend && UV_NO_SYNC=1 uv run python -m app.workers.pid_namespace_release --pid-namespace-inode $(PID_NAMESPACE_INODE)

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

retained-backup: backend-env
	cd backend && UV_NO_SYNC=1 uv run python -m app.db.retained_backup $(BACKUP_ARGS)

retained-restore: backend-env
	cd backend && UV_NO_SYNC=1 uv run python -m app.db.retained_restore $(RESTORE_ARGS)

retained-linux: backend-env
	cd backend && UV_NO_SYNC=1 uv run python -m app.db.retained_linux $(RETAINED_LINUX_ARGS)
