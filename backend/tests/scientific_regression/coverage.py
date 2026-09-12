"""Independent sentinels and executed semantic coverage of the frozen profile."""

import json
from typing import get_args

from app.schemas.scientific_specs import MethodName
from app.services.scientific_methods import Outcome
from tests.scientific_regression.profile import BACKEND

SENTINELS = {
    "preview-0001": (7, "0x1.f578811b1d92bp+1", "0x1.7b98f7d1d80bep+0", "0x1.f578811b1d92bp+1"),
    "preview-0003": (85, "0x1.7f2a5a469d734p+1", "0x1.507edac4d0726p+0", "0x1.7f2a5a469d734p+1"),
    "preview-0005": (31, "0x1.8318fc504816fp+0", "0x1.2c6c45959d6fep-1", "0x1.8318fc504816fp+0"),
    "preview-0007": (13, "0x1.08af8a0902de0p+7", "0x1.0f7c69159ede4p+6", "0x1.08af8a0902de0p+7"),
    "preview-0009": (19, "0x1.b6b59ddc1e796p+3", "0x1.04756d04ad959p+3", "0x1.b39aaa3ad18d2p+3"),
    "preview-0011": (56, "0x1.5c77b9e060fe4p+4", "0x1.5aee3150dae3ep+3", "0x1.5c77b9e060fe4p+4"),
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
            == "0x1.26b5eac162c4ap-1"
        )
        assert responses["product-interval-mean"]["result"]["accounting"]["included"] == 3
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
