.PHONY: hooks check-hooks metrics-ratchet metrics-baseline

hooks:
	git config core.hooksPath .githooks

check-hooks:
	@if [ "$$(git config --get core.hooksPath || true)" != ".githooks" ]; then \
		echo "Warning: repo hooks are not enabled. Run 'make hooks' to enable .githooks."; \
	fi

metrics-ratchet:
	python3 scripts/metrics_ratchet.py check

metrics-baseline:
	python3 scripts/metrics_ratchet.py tighten
