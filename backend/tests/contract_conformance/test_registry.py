"""Collected lane cases and explicit pending entries account for the golden."""

import json
from pathlib import Path

import pytest

from tests.contract_conformance._harness import operation_key, operations

pytestmark = pytest.mark.integration
PENDING = json.loads(Path(__file__).with_name("pending.json").read_text())


def test_every_operation_has_a_collected_case(request):
    expected = {operation_key(operation) for operation in operations()}
    registered = set()
    for item in request.session.items:
        callspec = getattr(item, "callspec", None)
        if callspec is not None and "operation" in callspec.params:
            registered.add(operation_key(callspec.params["operation"]))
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


@pytest.mark.parametrize("key,lane", sorted(PENDING.items()), ids=sorted(PENDING))
def test_pending_operation(key, lane):
    pytest.skip(f"pending lane {lane}")
