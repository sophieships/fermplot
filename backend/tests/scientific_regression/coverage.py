"""Independent sentinels and executed semantic coverage of the frozen profile."""

import json
from typing import get_args

from app.schemas.scientific_specs import MethodName
from app.services.scientific_methods import Outcome
from tests.scientific_regression.profile import BACKEND

SENTINELS = {
    "preview-0001": (12, "0x1.9b020c49ba5e3p+1", "0x1.af72015d867c4p+0", "0x1.999999999999ap+1"),
    "preview-0003": (15, "0x1.0e76c8b439581p+2", "0x1.b4df5e5833563p+0", "0x1.0e76c8b439581p+2"),
    "preview-0005": (16, "0x1.34189374bc6a8p+1", "0x1.456872b020c4ap+0", "0x1.34189374bc6a8p+1"),
    "preview-0007": (23, "0x1.1e51eb851eb85p+6", "0x1.156c30155ed4dp+5", "0x1.1e51eb851eb85p+6"),
    "preview-0009": (20, "0x1.19eb851eb851fp+2", "0x1.a182a9930be0ep+1", "0x1.b24dd2f1a9fbep+1"),
    "preview-0011": (25, "0x1.9d22d0e560419p+4", "0x1.b0a38327674d1p+3", "0x1.6ffbe76c8b439p+4"),
}


def executed_categories(response):
    return {
        response["result"]["method"],
        response["result"]["outcome"],
        response["window"]["kind"],
        "+".join(response["spec"]["selection"]["quality"]),
    }


def check_case(case, actual):
    assert set(actual["responses"]) == {response.key for response in case.responses}, case.key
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
        assert (
            responses["product-event-nearest"]["result"]["reason"]
            == "native_time_frame_incompatible"
        )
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
        expected = {"linear-rate": ((2 / 7).hex(), (4 / 7).hex(), "unit:g/L/h"),
                    "log-rate": ("0x1.62e42fefa39efp-1", "0x1.0000000000000p+0", "unit:fixture-1/h")}
        for key, (slope, r_squared, output) in expected.items():
            response = actual["responses"][key]
            result, fit = response["result"], response["result"]["fit"]
            assert result["value"]["hexadecimal"] == slope, f"independent rate slope {key}"
            assert fit["r_squared"]["hexadecimal"] == r_squared, f"independent rate R squared {key}"
            assert fit["n"] == result["accounting"]["included"] == 3
            assert fit["r_squared_reason"] is None and result["accounting"]["nonpositive"] == 0
            assert fit["actual_start_hours"]["hexadecimal"] == "0x0.0p+0"
            assert fit["actual_end_hours"]["hexadecimal"] == "0x1.8000000000000p+1"
            assert response["spec"]["output"]["unit_id"] == output
            assert response["rate"]["approval"]["input_basis"]["unit_id"] == "unit:g/L"
            assert response["resolver_exclusions"] == {} and response["selected_count"] == 3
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


def check_profile(profile, actual_cases):
    assert set(actual_cases) == {case.key for case in profile.cases}
    categories = set()
    for case in profile.cases:
        actual = actual_cases[case.key]
        check_case(case, actual)
        for response in actual["responses"].values():
            categories.update(executed_categories(response))
    required = (
        set(get_args(MethodName))
        | {outcome.value for outcome in Outcome}
        | {"all", "interval", "phase", "event", "good", "good+suspect"}
    )
    assert required <= categories, f"unexecuted scientific coverage: {required - categories}"
    previews = [case for case in profile.cases if case.kind == "preview"]
    assert len(previews) == 12 and len({case.model for case in previews}) == 6
    assert len([case for case in profile.cases if case.kind == "quality"]) == 6
