"""Scalar evaluation with resolved event-span windows."""

from uuid import UUID

import pytest
from test_scientific_methods import EVENT, PHASE, RUN, _input, _obs, _spec

from app.services.scientific_methods import ReasonCode, ResolvedInterval, Unresolved, evaluate

END_EVENT = UUID(int=812)
OTHER_EVENT = UUID(int=813)
OTHER_RUN = UUID(int=814)


def _event_span(*, explicit_end=True, bind_this_run=True):
    end = {"policy": "unique_event_kind:v1", "event_kind": "feed_start"}
    if explicit_end:
        bindings = [{"run_id": OTHER_RUN, "event_id": OTHER_EVENT}]
        if bind_this_run:
            bindings.append({"run_id": RUN, "event_id": END_EVENT})
        end = {"policy": "explicit_per_run:v1", "bindings": bindings}
    return {
        "kind": "event_span",
        "start": {"policy": "unique_event_kind:v1", "event_kind": "inoculation"},
        "end": end,
    }


def test_event_span_resolves_the_current_runs_binding_and_includes_both_bounds():
    spec = _spec("sample_mean:v1", window=_event_span())
    instance = ResolvedInterval(None, 2, 4, event_ids=(EVENT, END_EVENT))
    readings = [_obs("before", 90, 1), _obs("start", 2, 2), _obs("end", 6, 4), _obs("after", 90, 5)]

    result = evaluate(spec, _input(readings, window_instance=instance))

    assert result.value == 4
    assert (result.accounting.included, result.accounting.outside_window) == (2, 2)


def test_event_span_does_not_use_another_runs_explicit_binding():
    spec = _spec(window=_event_span(bind_this_run=False))
    instance = ResolvedInterval(None, 2, 4, event_ids=(EVENT, OTHER_EVENT))

    result = evaluate(spec, _input([_obs("inside", 6, 3)], window_instance=instance))

    assert (result.outcome, result.reason, result.value) == (
        "incompatible",
        "event_binding_missing",
        None,
    )
    assert result.accounting.included == 0


def test_event_span_rejects_a_resolved_event_that_conflicts_with_its_binding():
    spec = _spec(window=_event_span())
    instance = ResolvedInterval(None, 2, 4, event_ids=(EVENT, OTHER_EVENT))

    with pytest.raises(ValueError, match=r"^resolved event_span contradicts the explicit binding$"):
        evaluate(spec, _input([], window_instance=instance))


def test_a_phase_interval_cannot_supply_an_event_span():
    spec = _spec(window=_event_span(explicit_end=False))
    instance = ResolvedInterval(PHASE, 2, 4)

    with pytest.raises(
        ValueError, match=r"^an event_span needs a resolved interval with both event IDs$"
    ):
        evaluate(spec, _input([], window_instance=instance))


def test_a_reversed_event_span_returns_its_refusal_without_reducing_observations():
    spec = _spec(window=_event_span(explicit_end=False))
    run_input = _input(
        [_obs("candidate", 6, 3)], window_instance=Unresolved(ReasonCode.EVENT_SPAN_REVERSED)
    )

    result = evaluate(spec, run_input)

    assert (result.outcome, result.reason, result.value) == (
        "incompatible",
        "event_span_reversed",
        None,
    )
    assert result.accounting.included == 0


def test_event_span_rejects_a_refusal_from_an_unrelated_slot():
    spec = _spec(window=_event_span(explicit_end=False))
    run_input = _input([], window_instance=Unresolved(ReasonCode.ACQUISITION_AMBIGUOUS))

    with pytest.raises(
        ValueError, match=r"^acquisition_ambiguous is not a reason for window_instance$"
    ):
        evaluate(spec, run_input)
