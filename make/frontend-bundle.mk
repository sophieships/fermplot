.PHONY: frontend-bundle-budget

frontend-bundle-budget:
	$(FRONTEND_INSTALL)
	cd frontend && bun run build
	cd frontend && bun run check:bundle-budget --update
