"""Strict metadata input and scoped request identity contracts."""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.auth import require_idempotency_key
from app.core.digests import canonical_request_hash
from app.kernel.refusals import Refusal
from app.schemas.experiments import ExperimentCreate, ExperimentPatch


@pytest.mark.parametrize(
    "body",
    [
        {"name": "  ", "experiment_type": "other"},
        {"name": "Study", "experiment_type": "unknown"},
        {"name": "Study", "experiment_type": "other", "workspace_id": str(uuid4())},
        {"name": "Study", "experiment_type": "other", "objective": "a" * 10001},
    ],
)
def test_create_rejects_invalid_or_server_owned_fields(body):
    with pytest.raises(ValidationError):
        ExperimentCreate.model_validate(body)


@pytest.mark.parametrize(
    "body", [{}, {"name": None}, {"experiment_type": None}, {"status": "active"}]
)
def test_patch_requires_explicit_valid_metadata(body):
    with pytest.raises(ValidationError):
        ExperimentPatch.model_validate(body)


def test_optional_blanks_clear_and_omitted_patch_fields_stay_omitted():
    assert ExperimentPatch(program="  ", change_reason="cleanup").model_dump(
        mode="json", exclude_unset=True
    ) == {"program": None, "change_reason": "cleanup"}
    created = ExperimentCreate(name=" Study ", experiment_type="other", objective=" Goal ")
    assert created.name == "Study"
    assert created.objective == "Goal"


@pytest.mark.parametrize("key", [None, "short", "no spaces allowed", "a" * 129])
def test_idempotency_keys_are_bounded_and_required(key):
    with pytest.raises(Refusal) as caught:
        require_idempotency_key(key)
    assert caught.value.status == 422


def test_command_identity_canonicalizes_body_order_but_includes_path_and_precondition():
    common = dict(path={"experiment_id": "one"}, precondition='"experiment:one:1"')
    first = canonical_request_hash(body={"name": "Study", "program": "A"}, **common)
    assert first == canonical_request_hash(body={"program": "A", "name": "Study"}, **common)
    assert first == "7321812d4d7e696b01db2e20490f417489a1ec289c985dbe0b4650132c4eb5e6"
    assert first != canonical_request_hash(
        body={"name": "Study", "program": "A"},
        path={"experiment_id": "two"},
        precondition=common["precondition"],
    )
    assert first != canonical_request_hash(
        body={"name": "Study", "program": "A"},
        path=common["path"],
        precondition='"experiment:one:2"',
    )


@pytest.mark.parametrize("value", ["NaN", "Infinity", "1e999", "0.0000000000000000001", "9" * 39])
def test_condition_numeric_values_are_bounded_finite_decimal_strings(value):
    from app.schemas.experiment_design import ConditionValue

    with pytest.raises(ValidationError):
        ConditionValue(unit_id=uuid4(), factor_id=uuid4(), kind="planned", value_numeric=value)


def test_design_inputs_preserve_explicit_roles_and_recorded_provenance():
    from app.schemas.experiment_design import ConditionValue, UnitUpsert

    with pytest.raises(ValidationError):
        UnitUpsert(position=1)
    assert UnitUpsert(position=1, sample_role="control").sample_role == "control"
    with pytest.raises(ValidationError):
        ConditionValue(unit_id=uuid4(), factor_id=uuid4(), kind="recorded", value_numeric="7.2")
    value = ConditionValue(unit_id=uuid4(), factor_id=uuid4(), kind="planned", value_numeric="7.20")
    assert value.value_numeric == "7.20"


def test_design_page_limits_follow_the_bounded_list_contract():
    from app.main import app

    paths = app.openapi()["paths"]
    for resource in ("factors", "design-units", "conditions"):
        operation = paths[f"/api/experiments/{{experiment_id}}/{resource}"]["get"]
        limit = next(
            parameter for parameter in operation["parameters"] if parameter["name"] == "limit"
        )
        assert limit["schema"]["default"] == 50
        assert limit["schema"]["maximum"] == 200


@pytest.mark.parametrize("value", [True, 1.0, "1"])
def test_design_positions_require_integer_input(value):
    from app.schemas.experiment_design import FactorUpsert, UnitUpsert

    for model in (FactorUpsert, UnitUpsert):
        with pytest.raises(ValidationError):
            model(id=uuid4(), position=value)


@pytest.mark.parametrize("value", [1, 1.0, "true", False])
def test_destructive_design_flags_require_explicit_true(value):
    from app.schemas.experiment_design import ConditionClear, RetireDesignItem

    with pytest.raises(ValidationError):
        RetireDesignItem(id=uuid4(), retire=value)
    with pytest.raises(ValidationError):
        ConditionClear(unit_id=uuid4(), factor_id=uuid4(), kind="planned", clear=value)


@pytest.mark.parametrize(
    "destination",
    [
        {},
        {"unit_id": str(uuid4()), "unit": {"sample_role": "control"}},
        {"unit": {"label": "Missing role"}},
    ],
)
def test_execution_binding_requires_one_explicit_classified_destination(destination):
    from app.schemas.experiment_membership import ExecutionBinding

    with pytest.raises(ValidationError):
        ExecutionBinding(run_id=uuid4(), **destination)


def test_binding_unit_append_and_reasoned_unassignment_contracts():
    from app.schemas.experiment_membership import ExecutionBinding, ExecutionUnassign

    binding = ExecutionBinding(run_id=uuid4(), unit={"sample_role": "control"})
    assert binding.unit.position is None
    assert binding.unit.design_role == "unspecified"
    with pytest.raises(ValidationError):
        ExecutionUnassign(reason="  ")
    assert ExecutionUnassign(reason=" Source correction ").reason == "Source correction"


@pytest.mark.parametrize(
    "body",
    [
        {"action": "complete", "conclusion": " "},
        {"action": "complete", "conclusion": "Recorded", "acknowledge_incomplete": "true"},
        {"action": "reopen", "reason": " "},
        {"action": "restore", "reason": "Reviewed", "restore_as": "completed"},
        {"action": "start", "status": "completed"},
    ],
)
def test_lifecycle_rejects_implicit_acknowledgment_and_invalid_authored_fields(body):
    from pydantic import TypeAdapter

    from app.schemas.experiment_lifecycle import ExperimentTransition

    with pytest.raises(ValidationError):
        TypeAdapter(ExperimentTransition).validate_python(body)


def test_move_requires_explicit_nullable_home_and_strict_reference_acknowledgment():
    from app.schemas.experiment_moves import ExecutionMove

    fields = {"run_id": uuid4(), "experiment_id": uuid4(), "unit": {"sample_role": "blank"}}
    with pytest.raises(ValidationError):
        ExecutionMove(**fields)
    assert (
        ExecutionMove(**fields, expected_home_experiment_id=None).expected_home_experiment_id
        is None
    )
    with pytest.raises(ValidationError):
        ExecutionMove(
            **fields, expected_home_experiment_id=None, acknowledge_reference_removal="true"
        )


def test_duplicate_requires_name_and_explicit_boolean_reference_copy():
    from app.schemas.experiment_duplicate import ExperimentDuplicate

    for body in (
        {"name": " "},
        {"name": "Follow-up", "copy_references": "true"},
        {"name": "Follow-up", "unit_ids": []},
    ):
        with pytest.raises(ValidationError):
            ExperimentDuplicate(**body)
    assert ExperimentDuplicate(name=" Follow-up ").name == "Follow-up"
    assert ExperimentDuplicate(name="Follow-up").copy_references is False


def test_upload_destination_cannot_author_a_unit_or_choose_ownership():
    from app.schemas.upload_destination import UploadDestination

    for body in (
        {"experiment_id": uuid4(), "unit": {"sample_role": "control"}},
        {"experiment_id": uuid4(), "unit_id": uuid4(), "workspace_id": uuid4()},
    ):
        with pytest.raises(ValidationError):
            UploadDestination(**body)
