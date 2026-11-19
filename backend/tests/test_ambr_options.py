"""Channel selection and the canonical options of an ambr250 station interpretation."""

import json
import zipfile
from pathlib import Path

import pytest

from app.core.ambr import catalog as ambr_catalog
from app.core.ambr.options import channel_token, plan_interpretation
from app.core.ambr.refusal import AmbrRefusal
from app.core.record_producer_registry import is_current

FIXTURES = Path(__file__).parent / "fixtures" / "ambr"
PH_MEMBER = "01/pH (pH) 2622D5774C5568A15FF2F5CFC4E07FD0D67ED78D.all.csv"
TEMPERATURE_MEMBER = "01/Temperature ( deg C) 723D3D8724C9547CED46278DE940191323BD8CAE.all.csv"


def _refusal(path, channels=None, interval=None, timezone="UTC") -> AmbrRefusal:
    with pytest.raises(AmbrRefusal) as refused:
        plan_interpretation(path, timezone, channels, interval)
    return refused.value


def test_default_channels_are_the_eligible_core_keys_present_in_the_zip(ambr_station_zip):
    interpretation = plan_interpretation(ambr_station_zip(), "UTC")
    options = json.loads(interpretation.options)

    assert (interpretation.kind, interpretation.timezone) == ("timeseries", "UTC")
    assert is_current(interpretation)
    assert options["channels"] == ["DO (% air sat.)", "Temperature (°C)", "pH (pH)"]
    assert [member["path"] for member in options["members"]] == [
        "01/DO (% air sat.) A3989317B910D16E95FF83D48979CF4B0286F75A.all.csv",
        TEMPERATURE_MEMBER,
        PH_MEMBER,
    ]


def test_options_are_canonical_json_pinning_each_selected_member(ambr_station_zip):
    interpretation = plan_interpretation(
        ambr_station_zip(),
        "UTC",
        ["Temperature (°C)"],
        ("2020-02-26T00:00", "2020-02-27T00:00:00.5"),
    )

    assert interpretation.options == (
        '{"adapter_version":"ambr250_pegasus003_v1","channels":["Temperature (°C)"],'
        '"interval":{"end":"2020-02-27T00:00:00.5000000","start":"2020-02-26T00:00:00.0000000"},'
        '"member_manifest_digest":'
        '"b401ccefa5fb045a32f5744f8602bee10010ba089d2715b849f4306f76a3ca07",'
        '"members":[{"datatype":"double","mode":"Continuous","name":"Temperature",'
        f'"path":"{TEMPERATURE_MEMBER}",'
        '"role":"PresentValue",'
        '"sha256":"REDACTED",'
        '"units":"°C","variable_key":"Temperature (°C)"}],"station":"B01"}'
    )


def test_repacking_identical_members_in_another_order_keeps_the_options(ambr_station_zip):
    first = plan_interpretation(ambr_station_zip(), "UTC")
    repacked = plan_interpretation(
        ambr_station_zip(order=lambda names: sorted(names, reverse=True),
                         compression=zipfile.ZIP_STORED),
        "UTC",
    )

    assert repacked.options == first.options
    assert json.loads(repacked.options)["member_manifest_digest"] == (
        "012d31d92a3897afdc2f7ae47478069dfa012f2a1beb8d21a024fa83d9ce543e"
    )
    assert repacked.fingerprint == first.fingerprint


def test_a_changed_catalog_changes_the_manifest_digest(ambr_station_zip):
    original = plan_interpretation(ambr_station_zip(), "UTC")
    with zipfile.ZipFile(ambr_station_zip()) as archive:
        catalog_bytes = archive.read("VariableIdentifiers.txt")
    changed = plan_interpretation(
        ambr_station_zip({"VariableIdentifiers.txt": catalog_bytes + b"\r\n"}), "UTC"
    )

    assert json.loads(changed.options)["member_manifest_digest"] != json.loads(
        original.options
    )["member_manifest_digest"]


def test_a_different_channel_list_yields_a_different_fingerprint(ambr_station_zip):
    path = ambr_station_zip()

    default = plan_interpretation(path, "UTC")
    with_our = plan_interpretation(
        path, "UTC", ["DO (% air sat.)", "OUR (simple) (mmol/L/h)", "Temperature (°C)", "pH (pH)"]
    )

    assert with_our.fingerprint != default.fingerprint


def test_channel_order_in_the_request_does_not_change_the_options(ambr_station_zip):
    path = ambr_station_zip()

    assert (
        plan_interpretation(path, "UTC", ["pH (pH)", "DO (% air sat.)"]).options
        == plan_interpretation(path, "UTC", ["DO (% air sat.)", "pH (pH)"]).options
    )


def test_channel_token_is_sha256_over_length_delimited_identity():
    assert channel_token(PH_MEMBER, "B01", "pH (pH)") == (
        "ambr1:44492d998c83136334f63ae43397aab2c561bd02a4031f7e0b0f4e334178419d"
    )


@pytest.mark.parametrize(
    ("key", "code"),
    [
        ("Biomass (g/L)", "ambr_channel_not_in_catalog"),
        ("Temperature_Property (°C)", "ambr_channel_property"),
        ("Temperature_SP (°C)", "ambr_channel_setpoint"),
        ("Export enabled_SP", "ambr_channel_setpoint"),
        ("Pump A commanded flow rate (mL/h)", "ambr_channel_not_present_value"),
        ("Reference times", "ambr_channel_text_payload"),
        ("Pump B automatic pumping enabled", "ambr_channel_not_numeric"),
        ("Volume (mL)", "ambr_channel_extend_points_forward"),
        ("pH before offset (pH)", "ambr_channel_mode_unsupported"),
        ("pH offset (pH)", "ambr_channel_mode_unsupported"),
        ("RQ", "ambr_channel_unitless"),
        ("Stir speed (rpm)", "ambr_channel_not_in_package"),
    ],
)
def test_each_ineligible_channel_is_refused_with_its_code(ambr_station_zip, key, code):
    refusal = _refusal(ambr_station_zip(), [key])

    assert (refusal.code, refusal.context) == (
        code,
        {"refused_channels": [{"variable_key": key, "code": code}]},
    )


def test_a_conflicting_catalog_key_is_refused_and_other_keys_still_import(ambr_station_zip):
    with zipfile.ZipFile(ambr_station_zip()) as archive:
        catalog = archive.read("VariableIdentifiers.txt")
    conflicting = (
        "START_VARIABLE_ID_VERSION_1\r\nKEY=DO (% air sat.)\r\nNAME=DO\r\nUNITS=%\r\n"
        "MODE=Continuous\r\nDATATYPE=double\r\nROLE=PresentValue\r\nEND_VARIABLE_ID\r\n"
    ).encode()
    path = ambr_station_zip({"VariableIdentifiers.txt": catalog + b"\r\n" + conflicting})

    refusal = _refusal(path, ["DO (% air sat.)"])
    default = json.loads(plan_interpretation(path, "UTC").options)

    assert refusal.code == "ambr_channel_definition_conflict"
    assert default["channels"] == ["Temperature (°C)", "pH (pH)"]


def test_a_blank_unit_is_refused_as_unitless(ambr_station_zip):
    with zipfile.ZipFile(ambr_station_zip()) as archive:
        catalog = archive.read("VariableIdentifiers.txt")
    blank = catalog.replace(
        b"KEY=pH (pH)\r\nNAME=pH\r\nUNITS=pH", b"KEY=pH (pH)\r\nNAME=pH\r\nUNITS=   "
    )
    assert blank != catalog

    refusal = _refusal(ambr_station_zip({"VariableIdentifiers.txt": blank}), ["pH (pH)"])

    assert refusal.code == "ambr_channel_unitless"


def test_every_refused_channel_is_listed_and_the_first_sets_the_code(ambr_station_zip):
    refusal = _refusal(
        ambr_station_zip(), ["pH (pH)", "Temperature_SP (°C)", "RQ", "DO (% air sat.)"]
    )

    assert refusal.code == "ambr_channel_setpoint"
    assert refusal.context == {
        "refused_channels": [
            {"variable_key": "Temperature_SP (°C)", "code": "ambr_channel_setpoint"},
            {"variable_key": "RQ", "code": "ambr_channel_unitless"},
        ]
    }


def test_no_eligible_default_channel_refuses_with_every_core_key(ambr_station_zip):
    refusal = _refusal(
        ambr_station_zip(
            {PH_MEMBER: None, TEMPERATURE_MEMBER: None,
             "01/DO (% air sat.) A3989317B910D16E95FF83D48979CF4B0286F75A.all.csv": None}
        )
    )

    assert refusal.code == "ambr_no_channels"
    assert refusal.context["refused_channels"][:3] == [
        {"variable_key": "pH (pH)", "code": "ambr_channel_not_in_package"},
        {"variable_key": "Temperature (°C)", "code": "ambr_channel_not_in_package"},
        {"variable_key": "DO (% air sat.)", "code": "ambr_channel_not_in_package"},
    ]
    assert len(refusal.context["refused_channels"]) == 18


def test_a_refusal_repeats_only_the_start_of_an_overlong_requested_key(ambr_station_zip):
    refusal = _refusal(ambr_station_zip(), ["pH (pH)", "K" * 100_000])

    assert refusal.context == {
        "refused_channels": [{"variable_key": "K" * 200, "code": "ambr_channel_not_in_catalog"}]
    }
    assert len(refusal.message) < 200


def test_a_catalog_member_declared_past_the_bound_is_refused_before_it_is_read(
    ambr_station_zip, monkeypatch
):
    monkeypatch.setattr(ambr_catalog, "MAX_CATALOG_BYTES", 1000)
    declared = (FIXTURES / "VariableIdentifiers.txt").stat().st_size

    refusal = _refusal(ambr_station_zip())

    assert (refusal.code, refusal.context) == (
        "ambr_catalog_invalid",
        {"member": "VariableIdentifiers.txt", "declared_bytes": declared, "limit": 1000},
    )


@pytest.mark.parametrize(
    ("channels", "code"),
    [
        ([], "ambr_no_channels"),
        (["pH (pH)", "DO (% air sat.)", "pH (pH)"], "ambr_channel_duplicate"),
    ],
)
def test_an_empty_or_repeating_channel_list_is_refused(ambr_station_zip, channels, code):
    assert _refusal(ambr_station_zip(), channels).code == code


@pytest.mark.parametrize(
    "interval",
    [
        ("2020-02-26T00:00:00", "2020-02-26T00:00:00"),
        ("2020-02-27T00:00:00", "2020-02-26T00:00:00"),
        ("2020-02-26 00:00:00", "2020-02-27T00:00:00"),
        ("2020-02-26T00:00:00+00:00", "2020-02-27T00:00:00"),
        ("2020-02-30T00:00:00", "2020-03-01T00:00:00"),
        ("2020-02-26T00:00:00.12345678", "2020-02-27T00:00:00"),
        ("2020-02-26T00:00:00", "٢٠٢٠-02-27T00:00:00"),
    ],
)
def test_an_interval_that_is_not_a_naive_increasing_pair_is_refused(ambr_station_zip, interval):
    refusal = _refusal(ambr_station_zip(), interval=interval)

    assert (refusal.code, refusal.context) == (
        "ambr_interval_invalid",
        {"start": interval[0], "end": interval[1]},
    )


@pytest.mark.parametrize(
    ("timezone", "code"),
    [(None, "ambr_timezone_required"), ("", "ambr_timezone_required"),
     ("Mars/Olympus", "ambr_timezone_invalid")],
)
def test_the_station_clock_must_be_declared_as_an_iana_zone(ambr_station_zip, timezone, code):
    assert _refusal(ambr_station_zip(), timezone=timezone).code == code


def test_an_experiment_file_of_another_format_is_refused(ambr_station_zip):
    refusal = _refusal(ambr_station_zip({"ambr250 Experiment.txt": b"Something else\r\n"}))

    assert refusal.code == "ambr_experiment_format_unsupported"
