.PHONY: proving-ground-import
proving-ground-import:
	$(BACKEND_SYNC)
	cd backend && UV_NO_SYNC=1 uv run python -m tests.proving_ground $(if $(LAB),--lab "$(LAB)")
