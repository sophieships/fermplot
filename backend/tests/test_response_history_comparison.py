"""Which history differences are scientific and which are implementation or runtime metadata."""

import json
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.schemas.response_history import ResponseHistoryEntry
from app.services import response_history
from tests.test_response_foundation import _prepared_fixture


def _entry():
    _, spec, stored = _prepared_fixture()
    return ResponseHistoryEntry.model_validate_json(
        json.dumps(
            {
                "job_id": str(uuid4()),
                "spec_version_id": str(spec.id),
                "analysis_run_id": str(stored.pointer.analysis_run_id),
                "analysis_result_id": str(stored.pointer.analysis_result_id),
                "input_manifest_id": str(stored.pointer.input_manifest_id),
                "created_at": datetime.now(timezone.utc).isoformat(),
                "publication": {"freshness_reasons": []},
                "science": {
                    "spec": spec.spec.model_dump(mode="json"),
                    "scalar": stored.scalar,
                    "output_unit": stored.evidence["output_unit"],
                    "units": [stored.evidence["output_unit"]],
                    "metric_id": stored.evidence["metric_id"],
                    "metric_name": "Titer",
                    "acquisition": None,
                    "acquisition_reason": None,
                    "eligible_acquisition_count": 1,
                    "output_unit_reason": None,
                    "window": stored.evidence["window"],
                    "selected_count": 8,
                    "resolver_exclusions": {"observation_withheld": 1},
                    "run_origin_ts_utc": None,
                    "run_origin_kind": None,
                    "input_evidence": {
                        "digest": "a" * 64,
                        "observation_count": 8,
                        "provenance_count": 1,
                    },
                },
                "dependencies": {
                    "run_data_revision": "7",
                    "catalogue_epoch": "3",
                    "plan_registration_id": str(stored.pointer.plan_registration_id),
                    "plan_digest": stored.pointer.plan_digest,
                    "evaluator_implementation_digest": stored.pointer.implementation_digest,
                    "resolver_implementation_digest": stored.manifest_resolver,
                },
                "metadata": {
                    "runtime_python": "3.13.7",
                    "runtime_implementation": "CPython",
                    "release": None,
                },
            }
        )
    )


def _compare(before, after):
    return response_history.compare_response_history(
        before,
        after,
        experiment_id=uuid4(),
        response_id=uuid4(),
        run_id=before.science.scalar.run_id,
    )


def test_history_comparison_keeps_implementation_and_runtime_changes_non_scientific():
    before = _entry()
    after = before.model_copy(
        update={
            "job_id": uuid4(),
            "analysis_run_id": uuid4(),
            "input_manifest_id": uuid4(),
            "science": before.science.model_copy(
                update={
                    "scalar": before.science.scalar.model_copy(
                        update={"implementation_digest": "0" * 64}
                    ),
                }
            ),
            "dependencies": before.dependencies.model_copy(
                update={
                    "evaluator_implementation_digest": "0" * 64,
                    "resolver_implementation_digest": "1" * 64,
                }
            ),
            "metadata": before.metadata.model_copy(
                update={"runtime_python": "3.13.8", "release": "sha-test"},
            ),
        }
    )
    diff = _compare(before, after)
    assert not diff.scientific_changed and not diff.scientific_changes
    assert {change.path for change in diff.metadata_changes} == {
        "/dependencies/evaluator_implementation_digest",
        "/dependencies/resolver_implementation_digest",
        "/metadata/runtime_python",
        "/metadata/release",
    }


@pytest.mark.parametrize(
    "change,path",
    [
        ({"scalar": {"value": 13.500000000000002}}, "/science/scalar/value"),
        ({"scalar": {"origin_ids": ["different-real-origin"]}}, "/science/scalar/origin_ids"),
        (
            {"resolver_exclusions": {"observation_withheld": 2}},
            "/science/resolver_exclusions/observation_withheld",
        ),
        (
            {"window": {"kind": "all", "evidence": {"native_origin": "changed"}}},
            "/science/window/evidence",
        ),
        ({"input_evidence": {"digest": "0" * 64}}, "/science/input_evidence/digest"),
        ({"output_unit": {"factor_numerator": 2}}, "/science/output_unit/factor_numerator"),
    ],
)
def test_history_reports_exact_value_unit_window_exclusion_and_origin_changes(change, path):
    before = _entry()
    data = before.model_dump(mode="json")
    for key, values in change.items():
        data["science"][key].update(values)
    after = ResponseHistoryEntry.model_validate_json(json.dumps(data))
    diff = _compare(before, after)
    assert diff.scientific_changed
    assert path in {item.path for item in diff.scientific_changes}


def test_history_preserves_negative_zero_and_absent_evidence_fields():
    assert response_history._changes(-0.0, 0.0, "/value")
    changed = response_history._changes({}, {"proof": None}, "/evidence")
    assert changed[0].before == {} and changed[0].after == {"proof": None}
