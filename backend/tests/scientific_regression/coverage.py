"""Independent sentinels and executed semantic coverage of the frozen profile."""

import json
from math import isclose
from typing import get_args

from app.schemas.scientific_specs import ScalarMethodName
from app.services.scientific_methods import Outcome
from tests.scientific_regression.profile import BACKEND, BalanceCase

LINEAR_ERROR = "0x1.fabfa2e1bc555p-3"
LOG_ERROR = "0x1.fabfa2e1bc555p-57"
LN2 = "0x1.62e42fefa39efp-1"
SENTINELS = {
    "preview-0001": (12, "0x1.9b020c49ba5e3p+1", "0x1.af72015d867c4p+0", "0x1.999999999999ap+1"),
    "preview-0003": (15, "0x1.165604189374cp+2", "0x1.b70e9bebcb067p+0", "0x1.165604189374cp+2"),
    "preview-0005": (16, "0x1.33f7ced916873p+1", "0x1.4553f7ced9168p+0", "0x1.33f7ced916873p+1"),
    "preview-0007": (23, "0x1.1e51eb851eb85p+6", "0x1.1566d8602abdbp+5", "0x1.1e51eb851eb85p+6"),
    "preview-0009": (20, "0x1.1d1eb851eb852p+2", "0x1.a01a36e2eb1c4p+1", "0x1.b6a7ef9db22d1p+1"),
    "preview-0011": (25, "0x1.9d26e978d4fdfp+4", "0x1.b0aa64c2f837bp+3", "0x1.7000000000000p+4"),
}


def executed_categories(response):
    if response["spec"].get("schema_version") == 2:
        return {response["result"]["method"], response["result"]["outcome"]}
    return {
        response["result"]["method"],
        response["result"]["outcome"],
        response["window"]["kind"],
        "+".join(response["spec"]["selection"]["quality"]),
    }


def check_case(case, actual):
    assert set(actual["responses"]) == {response.key for response in case.responses}, case.key
    if isinstance(case, BalanceCase):
        for response in case.responses:
            result = actual["responses"][response.key]["result"]
            assert (result["method"], result["unit"], result.get("basis")) == (
                response.method,
                response.unit,
                response.basis,
            ), f"{case.key}/{response.key}: balance output identity"
            if isinstance(response.expected, tuple):
                assert result["outcome"] == "bounded"
                assert result.get("value") is None and result.get("display_value") is None
                values = [result["bounds"][end] for end in ("lower", "upper")]
                expected = response.expected
            else:
                assert result["outcome"] == "value"
                values, expected = [result["value"]], (response.expected,)
            for value, target in zip(values, expected, strict=True):
                assert isclose(float.fromhex(value["hexadecimal"]), target, abs_tol=5e-7), (
                    f"independent sentinel {case.key}/{response.key}: expected {target}"
                )
        check_balance_evidence(case, actual["responses"])
        return
    for response in case.responses:
        executed = executed_categories(actual["responses"][response.key])
        assert set(response.coverage) <= executed, (
            f"{case.key}/{response.key}: promised {response.coverage}, executed {executed}"
        )
    if case.key in SENTINELS:
        count, *values = SENTINELS[case.key]
        for key, hexadecimal in zip(
            ("product-max", "product-mean", "product-last"), values, strict=True
        ):
            result = actual["responses"][key]["result"]
            assert result["value"]["hexadecimal"] == hexadecimal, (
                f"independent sentinel {case.key}/{key}"
            )
            assert result["accounting"]["included"] == count
    if case.key == "preview-0001":
        responses = actual["responses"]
        assert (
            responses["product-interval-mean"]["result"]["value"]["hexadecimal"]
            == "0x1.828f5c28f5c29p-2"
        )
        assert responses["product-interval-mean"]["result"]["accounting"]["included"] == 2
        event = responses["product-event-nearest"]["result"]
        assert event["value"]["hexadecimal"] == "0x1.be76c8b439581p-3"
        assert event["accounting"]["included"] == 1
        assert (
            responses["product-phase-mean"]["result"]["reason"] == "native_time_frame_incompatible"
        )
    if case.kind == "quality" and case.quality_setup:
        truth = next(
            artifact for artifact in case.artifacts if artifact.path.endswith(".truth.json")
        )
        flags = actual["ingestion"]["quality_flags"]
        for expected in json.loads((BACKEND / truth.path).read_text())["expected_validation_flags"]:
            rule = expected["rule"]
            matching = [
                item
                for item in flags
                if item["origin"]["column_name"] == expected["metric"]
                and any(
                    flag["rule"] == rule
                    or (rule == "range" and flag["rule"] in {"below_range", "above_range"})
                    for flag in item["flags"]
                )
            ]
            assert matching, f"{case.key}: missing injected {rule} flag"
            times = [float.fromhex(item["time_hours"]["hexadecimal"]) for item in matching]
            if expected["time_hours"] is not None:
                assert expected["time_hours"] in times
            else:
                assert any(expected["start_h"] <= time <= expected["end_h"] for time in times)
    if case.kind == "rate":
        # Independent three-point normal equations; binary64 ln2/ln8 are pinned below.
        expected = {
            "linear-rate": ((2 / 7).hex(), (4 / 7).hex(), LINEAR_ERROR, "unit:g/L/h"),
            "log-rate": (LN2, "0x1.0000000000000p+0", LOG_ERROR, "unit:fixture-1/h"),
        }
        for key, (slope, r_squared, standard_error, output) in expected.items():
            response = actual["responses"][key]
            result, fit = response["result"], response["result"]["fit"]
            assert result["value"]["hexadecimal"] == slope, f"independent rate slope {key}"
            assert fit["r_squared"]["hexadecimal"] == r_squared, f"independent rate R squared {key}"
            assert fit["n"] == result["accounting"]["included"] == 3
            assert fit["r_squared_reason"] is None and result["accounting"]["nonpositive"] == 0
            assert fit["standard_error"]["hexadecimal"] == standard_error, f"standard error {key}"
            assert fit["degrees_of_freedom"] == 1 and fit["standard_error_reason"] is None
            assert fit["residual_autocorrelation"]["hexadecimal"] == (-9 / 14).hex()
            assert fit["actual_start_hours"]["hexadecimal"] == "0x0.0p+0"
            assert fit["actual_end_hours"]["hexadecimal"] == "0x1.8000000000000p+1"
            assert response["spec"]["output"]["unit_id"] == output
            assert response["rate"]["approval"]["input_basis"]["unit_id"] == "unit:g/L"
            assert response["resolver_exclusions"] == {} and response["selected_count"] == 3
    if case.kind == "aligned":
        check_aligned(case, actual)
    if case.kind == "edge":
        responses = actual["responses"]
        assert responses["phase-mean"]["result"]["value"]["hexadecimal"] == float(22.5).hex()
        assert responses["event-nearest"]["result"]["value"]["hexadecimal"] == float(25).hex()
        assert (
            responses["event-nearest"]["result"]["distance_hours"]["hexadecimal"]
            == float(0.25).hex()
        )
        assert responses["event-tie"]["result"]["tie_count"] == 2
        assert responses["event-missing"]["result"]["reason"] == "no_candidate_within_tolerance"
        assert responses["offset-min"]["result"]["value"]["hexadecimal"] == float(68).hex()
        assert responses["manual-zero"]["result"]["value"]["hexadecimal"] == float(0).hex()
        assert responses["manual-censored"]["result"]["accounting"]["missing_value"] == 1
        assert responses["manual-projection"]["resolver_exclusions"] == {"projection_alias": 1}
    if case.kind == "censoring":
        responses = actual["responses"]
        effects = actual["reads"]["effects"]
        assert effects["reporting-limit-peak"] == {
            "outcome": "fitted",
            "withheld": None,
            "exclusions": {},
            "fitted_values": [
                {"kind": "finite", "hexadecimal": float(value).hex()} for value in (3, 4, 5, 6)
            ],
        }
        assert effects["reporting-limit-mean"] == {
            "outcome": "withheld",
            "withheld": "censored_response",
            "exclusions": {"censored_response": 1},
            "fitted_values": [],
        }
        for key in effects:
            assert responses[key]["result"]["value"]["hexadecimal"] == float(3).hex()
            assert responses[key]["censoring_bounds"] == {
                "left_count": 1,
                "largest_left_limit": {"kind": "finite", "hexadecimal": float(1).hex()},
                "right_count": 0,
                "smallest_right_limit": None,
            }


def check_balance_evidence(case, responses):
    if case.key == "balance-productivity-final-draw":
        # Without the 1.5 L draw V = 2, 40/21 and 2 L at 1, 2 and 4 h, so its integral is 41/7 L·h.
        # Formation is 12 g/L * 2 L - 4 g/L * 2 L = 16 g, and 16 / (41/7) = 112/41 g/(L·h).
        result = responses["productivity"]["result"]
        assert result["volume_source"] == "weight_over_density"
        assert result["accounting"]["run.volume"]["included"] == 2
        assert result["accounting"]["run.density"]["included"] == 5
        assert result["opening_amount"]["source"] == "measured"
        assert result["opening_amount"]["time_hours"]["hexadecimal"] == float(1).hex()
        assert result["actual_start_hours"]["hexadecimal"] == float(1).hex()
        assert result["actual_end_hours"]["hexadecimal"] == float(4).hex()
        assert result["productivity"]["sample_share"]["hexadecimal"] == float(0).hex()
    if case.key == "balance-integrals-off-ivcd-clock":
        # X = 1, 2 and 3e9 cells/L and V = 1, 1.05 and 1.1 L, one day apart:
        # IVCD = 1.5e9 + 2.5e9 cells·day/L and IVCC = 1.55e9 + 2.7e9 cells·day.
        result = responses["integrals"]["result"]
        integrals = result["viable_cell_integrals"]
        for key, target in (("ivcc_cell_days", 4.25e9), ("ivcd_cell_days_per_l", 4.0e9)):
            assert isclose(float.fromhex(integrals[key]["hexadecimal"]), target, rel_tol=1e-12), key
        assert integrals.get("reported") is None
        assert integrals["reported_reason"] == "native_time_frame_incompatible"
        assert result["unread_inputs"] == ["run.reported_ivcd"]
        assert not any(result["accounting"]["run.reported_ivcd"].values())


def check_aligned(case, actual):
    responses, reads = actual["responses"], actual["reads"]["responses"]
    interval = responses["interval-rate"]
    result, fit = interval["result"], interval["result"]["fit"]
    # Values 1, 2 and 4 at hours 1 to 3 lie on ln y = (t - 1) ln 2: slope ln 2, R² 1.
    assert result["value"]["hexadecimal"] == LN2, f"{case.key}: independent aligned rate"
    assert fit["n"] == result["accounting"]["included"] == 3
    assert fit["r_squared"]["hexadecimal"] == float(1).hex()
    assert fit["actual_start_hours"]["hexadecimal"] == float(1).hex()
    assert fit["actual_end_hours"]["hexadecimal"] == float(3).hex()
    declared = case.run_origin == "declared"
    resolved = ("hours-phase-rate", "instant-phase-rate") if declared else ("hours-phase-rate",)
    for key in resolved:
        phase = responses[key]
        assert phase["window"]["kind"] == "phase", f"{case.key}/{key}"
        for field in ("start_hours", "end_hours"):
            assert phase["window"][field] == interval["window"][field], f"{case.key}/{key}"
        for field in (
            "result",
            "rate",
            "selected_count",
            "resolver_exclusions",
            "prepared_input_digest",
            "prepared_input_count",
        ):
            assert phase[field] == interval[field], (
                f"{case.key}/{key}: {field} differs from the equivalent interval window"
            )
        assert reads[key]["scalar"] == reads["interval-rate"]["scalar"], f"{case.key}/{key}"
    origin = None if case.run_origin == "none" else case.run_origin
    for key in ("hours-phase-rate", "instant-phase-rate", "instant-event"):
        window = responses[key]["window"]
        assert responses[key]["run_origin_kind"] == origin, f"{case.key}/{key}"
        assert window["evidence"]["clock_alignment"]["kind"] == "run_zero", f"{case.key}/{key}"
    event = responses["instant-event"]
    if declared:
        assert event["window"]["event_hours"]["hexadecimal"] == float(2).hex()
        assert event["result"]["value"]["hexadecimal"] == float(2).hex()
    else:
        for key in ("instant-phase-rate", "instant-event"):
            assert responses[key]["result"]["reason"] == "native_time_frame_incompatible", (
                f"{case.key}/{key}: an instant placed on an aligned clock without a declared origin"
            )


def check_profile(profile, actual_cases):
    assert set(actual_cases) == {case.key for case in profile.cases}
    categories = set()
    for case in profile.cases:
        actual = actual_cases[case.key]
        check_case(case, actual)
        for response in actual["responses"].values():
            categories.update(executed_categories(response))
    required = (
        set(get_args(ScalarMethodName))
        | {outcome.value for outcome in Outcome}
        | {"all", "interval", "phase", "event", "good", "good+suspect"}
    )
    assert required <= categories, f"unexecuted scientific coverage: {required - categories}"
    previews = [case for case in profile.cases if case.kind == "preview"]
    assert len(previews) == 12 and len({case.model for case in previews}) == 6
    assert len([case for case in profile.cases if case.kind == "quality"]) == 6
    assert {case.run_origin for case in profile.cases if case.kind == "aligned"} == {
        "declared",
        "derived",
        "none",
    }
