.PHONY: proving-ground-import proving-ground
PROVING_LAB = $(if $(LAB),--lab "$(LAB)")
PROVING_COMMAND = uv run python -m tests.proving_ground --browser $(PROVING_LAB) $(if $(PREPARED),--prepared "$(abspath $(PREPARED))") $(if $(DRIVER),--driver "$(abspath $(DRIVER))") $(if $(AGENT),--agent "$(abspath $(AGENT))")

proving-ground-import:
	$(BACKEND_SYNC)
	cd backend && UV_NO_SYNC=1 uv run python -m tests.proving_ground $(PROVING_LAB)

proving-ground:
	$(BACKEND_SYNC)
	$(FRONTEND_INSTALL)
	cd frontend && node node_modules/@playwright/test/cli.js install --only-shell $(PLAYWRIGHT_INSTALL_ARGS) chromium
ifneq ($(strip $(PROVING_URL)$(PROVING_DATABASE_URL)),)
	cd backend && UV_NO_SYNC=1 $(PROVING_COMMAND)
else
	cd backend && UV_NO_SYNC=1 uv run python -m app.db.test_database run --reset -- $(PROVING_COMMAND)
endif
