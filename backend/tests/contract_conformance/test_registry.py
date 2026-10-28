"""Collected lane cases and explicit pending entries account for the golden."""

import importlib
import inspect
import json
from pathlib import Path

import pytest

from tests.contract_conformance._harness import operation_key, operations

pytestmark = pytest.mark.integration
PENDING = json.loads(Path(__file__).with_name("pending.json").read_text())


def _lane_operations():
    registered = set()
    for path in Path(__file__).parent.glob("test_*.py"):
        if path.stem == "test_registry":
            continue
        module = importlib.import_module(f"tests.contract_conformance.{path.stem}")
        for name, function in vars(module).items():
            if not name.startswith("test_") or not inspect.isfunction(function):
                continue
            for mark in getattr(function, "pytestmark", []):
                if mark.name != "parametrize":
                    continue
                names = [part.strip() for part in mark.args[0].split(",")]
                if "operation" not in names:
                    continue
                index = names.index("operation")
                for parameter in mark.args[1]:
                    values = getattr(parameter, "values", None)
                    operation = values[index] if values is not None else parameter
                    registered.add(operation_key(operation))
    return registered


def test_every_operation_has_a_collected_case():
    expected = {operation_key(operation) for operation in operations()}
    registered = _lane_operations()
    pending = set(PENDING)
    missing = expected - registered - pending
    duplicate = registered & pending
    extra = (registered | pending) - expected
    assert not (missing or duplicate or extra), (
        f"Unregistered conformance operations: {sorted(missing)}\n"
        f"Both registered and pending: {sorted(duplicate)}\n"
        f"Unknown operations: {sorted(extra)}"
    )
    print(f"Conformance registry: {len(registered)}/{len(expected)} collected lane operations; "
          f"{len(pending)} pending")


@pytest.mark.xfail(strict=True, reason="lanes in flight")
def test_no_operation_is_pending():
    assert not PENDING, f"{len(PENDING)} operations pending lane coverage"


@pytest.mark.parametrize("key,lane", [
    pytest.param(key, lane, id=key, marks=pytest.mark.skip(reason=f"pending lane {lane}"))
    for key, lane in sorted(PENDING.items())
])
def test_pending_operation(key, lane):
    pytest.skip(f"pending lane {lane}")
