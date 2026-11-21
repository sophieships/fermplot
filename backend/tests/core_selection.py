"""Pytest plugin that narrows the files the pull-request gate runs only for their ``core`` tests."""

import os


def pytest_collection_modifyitems(config, items):
    """Deselect the unmarked tests of files the gate runs only for their ``core`` tests.

    ``scripts/test_changed.py`` names those files in ``CORE_ONLY_TEST_PATHS``.
    """
    core_only = {
        (config.invocation_params.dir / path).resolve()
        for path in os.getenv("CORE_ONLY_TEST_PATHS", "").split()
    }
    if not core_only:
        return
    kept, deselected = [], []
    for item in items:
        unmarked = item.path.resolve() in core_only and item.get_closest_marker("core") is None
        (deselected if unmarked else kept).append(item)
    if deselected:
        config.hook.pytest_deselected(items=deselected)
        items[:] = kept
