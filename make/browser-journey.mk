.PHONY: ci-browser-journey

ci-browser-journey:
	$(FRONTEND_INSTALL)
	cd frontend && node node_modules/@playwright/test/cli.js install --only-shell $(PLAYWRIGHT_INSTALL_ARGS) chromium
	cd backend && uv sync --locked --no-dev --group test
	cd backend && UV_NO_SYNC=1 uv run python -m app.db.test_database run --reset -- uv run python -m tests.browser_journey run
