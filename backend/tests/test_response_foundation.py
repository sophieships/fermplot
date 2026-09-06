"""Pure contracts of response authoring, admission, plan coverage and process identity."""

import sys
import threading
from datetime import datetime, timedelta, timezone
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.experiment_responses import RecomputeRequest, ResponseUpsert
from app.services.experiment_responses import canonical_spec_digest
from app.services.pilot_catalogue_plans import plan_admission_refusal
from app.services.response_jobs import job_request_hash
from app.services.scientific_admission import (
    PAIR_LIMIT_PER_COMMAND,
    AdmissionRefused,
    assert_queue_capacity,
)
from app.workers import process_identity
from app.workers.response_control import (
    AttemptRefused,
    ClaimedAttempt,
    ResponseAttemptGuard,
)
from app.workers.response_watchdog import ResponseWatchdog

METRIC = uuid4()
UNIT = uuid4()
SPEC = {
    "input": {"metric_id": str(METRIC), "source_kind": "measurements"},
    "calculation": {"method": "max:v1"},
    "output": {"unit_id": str(UNIT)},
}


def test_new_responses_need_label_position_and_spec_and_cannot_null_required_fields():
    complete = ResponseUpsert(label="Titer", position=1, spec=SPEC)
    assert complete.spec.selection.quality == ("good",)
    with pytest.raises(ValidationError, match="require label, position and spec"):
        ResponseUpsert(label="Titer", position=1)
    with pytest.raises(ValidationError, match="spec cannot be null"):
        ResponseUpsert(id=uuid4(), spec=None)
    with pytest.raises(ValidationError):
        ResponseUpsert(id=uuid4(), unknown="field")


@pytest.mark.parametrize(
    "value,message",
    [("NaN", "must be decimal strings"), ("Infinity", "must be decimal strings"),
     ("1e40", "38 digits"), ("1." + "0" * 19, "18 fractional")],
)
def test_objective_values_are_finite_bounded_decimal_strings(value, message):
    with pytest.raises(ValidationError, match=message):
        ResponseUpsert(id=uuid4(), target_value=value)
    assert ResponseUpsert(id=uuid4(), target_value="7.20").target_value == "7.20"


def test_recompute_selection_is_unique_and_bounded():
    run = uuid4()
    version = uuid4()
    with pytest.raises(ValidationError, match="run_ids must be unique"):
        RecomputeRequest(run_ids=[run, run], spec_version_ids=[version])
    with pytest.raises(ValidationError, match="at most 12 items"):
        RecomputeRequest(run_ids=[run], spec_version_ids=[uuid4() for _ in range(13)])
    with pytest.raises(ValidationError, match="at most 512 items"):
        RecomputeRequest(run_ids=[uuid4() for _ in range(513)], spec_version_ids=[version])
    largest = RecomputeRequest(
        run_ids=[uuid4() for _ in range(512)], spec_version_ids=[uuid4() for _ in range(12)]
    )
    assert len(largest.run_ids) * len(largest.spec_version_ids) == 6144


def test_spec_digest_is_canonical_and_request_hash_pins_plan_and_implementation():
    first = canonical_spec_digest({"b": 1, "a": {"y": 2, "x": 3}})
    assert first == canonical_spec_digest({"a": {"x": 3, "y": 2}, "b": 1})
    base = dict(
        run_id=uuid4(), spec_version_id=uuid4(), spec_digest="a" * 64, method="max:v1",
        implementation_digest="b" * 64, plan_digest="c" * 64,
    )
    assert job_request_hash(**base) == job_request_hash(**base)
    assert job_request_hash(**{**base, "plan_digest": "d" * 64}) != job_request_hash(**base)


def test_plan_coverage_requires_the_metric_and_the_exact_output_identity():
    source = uuid4()
    plan = {
        "metrics": [
            {
                "metric_id": str(METRIC),
                "canonical_unit_id": str(UNIT),
                "dimensionless": False,
                "source_unit_ids": [str(source)],
            },
            {"metric_id": str(uuid4()), "canonical_unit_id": None, "dimensionless": True,
             "source_unit_ids": []},
        ]
    }
    unitless = plan["metrics"][1]["metric_id"]
    refusal = lambda **kw: plan_admission_refusal(plan, **kw)  # noqa: E731
    assert refusal(metric_id=METRIC, output_unit_id=UNIT, output_dimensionless=False) is None
    assert refusal(metric_id=METRIC, output_unit_id=source, output_dimensionless=False) is None
    assert refusal(metric_id=METRIC, output_unit_id=uuid4(), output_dimensionless=False) == (
        "output_conversion_not_approved"
    )
    assert refusal(metric_id=METRIC, output_unit_id=None, output_dimensionless=True) == (
        "output_conversion_not_approved"
    )
    assert refusal(metric_id=uuid4(), output_unit_id=UNIT, output_dimensionless=False) == (
        "metric_not_approved"
    )
    assert refusal(metric_id=unitless, output_unit_id=None, output_dimensionless=True) is None


def test_pair_limit_refuses_before_any_database_count():
    with pytest.raises(AdmissionRefused) as caught:
        assert_queue_capacity(None, uuid4(), PAIR_LIMIT_PER_COMMAND + 1)
    assert caught.value.detail == {
        "code": "selection_too_large",
        "requested": PAIR_LIMIT_PER_COMMAND + 1,
        "limit": PAIR_LIMIT_PER_COMMAND,
    }


def _claimed(**overrides) -> ClaimedAttempt:
    now = datetime.now(timezone.utc)
    values = dict(
        attempt_id=uuid4(), token=uuid4(), job_id=uuid4(), workspace_id=uuid4(),
        experiment_id=uuid4(), run_id=uuid4(), response_id=uuid4(), spec_version_id=uuid4(),
        attempt_number=1, claimed_at=now, sql_deadline_at=now + timedelta(seconds=300),
        wall_deadline_at=now + timedelta(seconds=600), lease_seconds=120,
    )
    values.update(overrides)
    return ClaimedAttempt(**values)


def test_claimed_attempt_survives_the_handshake_serialisation():
    claimed = _claimed()
    assert ClaimedAttempt.from_dict(claimed.as_dict()) == claimed
    assert all(isinstance(value, (str, int)) for value in claimed.as_dict().values())


def test_guard_refuses_after_stop_or_wall_deadline_without_touching_the_database():
    stop = threading.Event()
    guard = ResponseAttemptGuard(None, _claimed(), stop=stop, wall_deadline_monotonic=monotonic() + 60)
    guard.check_active()
    stop.set()
    with pytest.raises(AttemptRefused, match="cancelled"):
        guard.check_active()
    expired = ResponseAttemptGuard(None, _claimed(), stop=threading.Event(), wall_deadline_monotonic=monotonic() - 1)
    with pytest.raises(AttemptRefused, match="deadline_exceeded"):
        expired.check_active()


def test_stat_parser_survives_spaces_and_parentheses_in_the_command_name():
    stat = "4242 (python -m (x)) S 1 4242 4242 0 -1 4194560 " + " ".join(["0"] * 12) + " 987654 0 0"
    assert process_identity.parse_start_ticks(stat) == 987654


def test_containment_prerequisites_are_refused_outside_linux():
    if sys.platform.startswith("linux"):
        process_identity.require_linux_pidfd()
    else:
        with pytest.raises(process_identity.ProcessContainmentUnavailable, match="linux"):
            process_identity.require_linux_pidfd()


def test_watchdog_reason_prefers_recorded_terminal_then_cancel_then_deadline():
    now = datetime.now(timezone.utc)
    watchdog = ResponseWatchdog(None, host=None)
    reason = watchdog._reason
    attempt = SimpleNamespace(finished_at=None, terminal_reason=None, cancel_requested_at=None,
                              wall_deadline_at=now + timedelta(seconds=5))
    assert reason(attempt, now) == "lease_expired"
    attempt.wall_deadline_at = now - timedelta(seconds=1)
    assert reason(attempt, now) == "deadline_exceeded"
    attempt.cancel_requested_at = now
    assert reason(attempt, now) == "cancelled"
    attempt.finished_at, attempt.terminal_reason = now, "published"
    assert reason(attempt, now) == "published"
