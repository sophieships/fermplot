.PHONY: ci-browser-journey perf-smoke

perf-smoke: backend-env frontend-env
	cd frontend && node node_modules/@playwright/test/cli.js install --only-shell chromium
	cd backend && UV_NO_SYNC=1 uv run python -m scripts.performance.open_run

BROWSER_ENGINE ?= chromium
ci-browser-journey:
	@case "$(BROWSER_ENGINE)" in chromium|firefox|webkit) ;; *) echo "Choose chromium, firefox or webkit"; exit 2 ;; esac
	$(FRONTEND_INSTALL)
	cd frontend && node node_modules/@playwright/test/cli.js install --only-shell $(PLAYWRIGHT_INSTALL_ARGS) "$(BROWSER_ENGINE)"
	cd backend && uv sync --locked --no-dev --group test
	cd backend && BROWSER_ENGINE="$(BROWSER_ENGINE)" UV_NO_SYNC=1 uv run python -m app.db.test_database run --reset -- uv run python -m tests.browser_journey run
