.PHONY: proving-ground-import
proving-ground-import:
	$(BACKEND_SYNC)
	cd backend && UV_NO_SYNC=1 uv run python -m tests.proving_ground $(if $(LAB),--lab "$(LAB)")

.PHONY: proving-ground
proving-ground: proving-ground-import
	$(FRONTEND_INSTALL)
	cd frontend && node node_modules/@playwright/test/cli.js install --only-shell $(PLAYWRIGHT_INSTALL_ARGS) chromium
	cd backend && UV_NO_SYNC=1 uv run python -m app.db.test_database run --reset -- \
		uv run python -m tests.proving_ground.browser $(if $(LAB),--lab "$(LAB)") $(if $(DRIVER),--driver "$(abspath $(DRIVER))")
