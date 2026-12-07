"""Author and prepare balance responses in API tests."""

from uuid import UUID, uuid4

from app.services.retained_balance_preparation import prepare_retained_balance
from app.services.retained_reservation import ScalarReservation
from tests.response_fixtures import _put_responses, _versions
from tests.retained_execution_fixtures import SyntheticAttemptGuard


def balance_spec(method, **roles):
    return {
        "schema_version": 2,
        "inputs": {
            role: {"metric_id": str(metric), "source_kind": "assay_results"}
            for role, metric in roles.items()
        },
        "calculation": {"method": method, "parameters": {"max_bracket_gap_hours": 1.0}},
    }


def _prepared(lab, spec, plan, *, label="Yield"):
    return _prepare_version(lab, _author_version(lab, spec, label=label), plan)


def _author_version(lab, spec, *, label="Yield"):
    authored = _put_responses(
        lab.client,
        lab.experiment,
        {
            "responses": [
                {"label": label, "position": 1, "is_primary": label == "Yield", "spec": spec}
            ],
        },
    )
    assert authored.status_code == 200, authored.text
    version = _versions(lab.client, lab.experiment)[label]["active_spec"]["id"]
    return UUID(version)


def _prepare_version(lab, version, plan):
    fixture = lab.fixture
    return prepare_retained_balance(
        fixture.engine,
        fixture.actor,
        lab.run,
        version,
        ScalarReservation(uuid4(), uuid4(), 8 * 1024**2),
        SyntheticAttemptGuard(),
        catalogue_plan=plan,
        storage_root=fixture.root,
    )
