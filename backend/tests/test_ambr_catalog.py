"""The ambr250 VariableIdentifiers.txt catalog parser."""

from pathlib import Path

import pytest

from app.core.ambr import lines as ambr_lines
from app.core.ambr.catalog import ChannelDefinition, parse_catalog
from app.core.ambr.refusal import AmbrRefusal

CATALOG = (Path(__file__).parent / "fixtures" / "ambr" / "VariableIdentifiers.txt").read_bytes()


def _block(**fields: str) -> bytes:
    lines = ["START_VARIABLE_ID_VERSION_1"]
    lines += [f"{name}={value}" for name, value in fields.items()]
    lines.append("END_VARIABLE_ID")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("utf-8")


def _catalog(*blocks: bytes) -> bytes:
    return "﻿Variable identifiers, Format Version 2.0\r\n\r\n".encode() + b"".join(blocks)


def test_real_catalog_excerpt_parses_each_key_once_with_its_occurrences():
    catalog = parse_catalog(CATALOG)

    assert catalog.conflicts == {}
    assert catalog.definitions["OUR (simple) (mmol/L/h)"] == ChannelDefinition(
        key="OUR (simple) (mmol/L/h)",
        name="OUR (simple)",
        units="mmol/L/h",
        mode="Continuous",
        datatype="double",
        role="PresentValue",
        flags=frozenset(),
    )
    assert catalog.occurrences == {
        "Temperature (°C)": 1,
        "pH (pH)": 1,
        "DO (% air sat.)": 1,
        "Stir speed (rpm)": 1,
        "OUR (simple) (mmol/L/h)": 1,
        "Pump B automatic pumping enabled": 1,
        "Pump A commanded flow rate (mL/h)": 1,
        "Volume (mL)": 1,
        "RQ": 1,
        "Reference times": 1,
        "pH before offset (pH)": 1,
        "pH offset (pH)": 1,
        "Temperature_SP (°C)": 1,
        "Export enabled_SP": 1,
        "Temperature_Property (°C)": 2,
        "Base flow rate_Property (mL/h)": 3,
    }


def test_bare_flag_lines_are_kept_as_flags():
    catalog = parse_catalog(CATALOG)

    assert catalog.definitions["Export enabled_SP"].flags == frozenset(
        {"No present value", "Setpoint is directly effective"}
    )
    assert catalog.definitions["Export enabled_SP"].units == ""


def test_identical_and_description_only_duplicates_collapse_to_one_definition():
    catalog = parse_catalog(CATALOG)

    assert catalog.definitions["Temperature_Property (°C)"].role == "Property"
    assert catalog.definitions["Base flow rate_Property (mL/h)"] == ChannelDefinition(
        key="Base flow rate_Property (mL/h)",
        name="Base flow rate",
        units="mL/h",
        mode="Property",
        datatype="double",
        role="Property",
        flags=frozenset(),
    )


@pytest.mark.parametrize(
    ("changed", "differing"),
    [
        ({"UNITS": "mmol/h"}, ("UNITS",)),
        ({"DATATYPE": "int"}, ("DATATYPE",)),
        ({"ROLE": "Property"}, ("ROLE",)),
    ],
)
def test_a_key_whose_blocks_disagree_on_a_defining_field_is_a_conflict(changed, differing):
    base = {
        "KEY": "CER (mmol/L/h)",
        "NAME": "CER",
        "UNITS": "mmol/L/h",
        "MODE": "Continuous",
        "DATATYPE": "double",
        "ROLE": "PresentValue",
    }
    other = _block(KEY="RQ", NAME="RQ", UNITS="", MODE="Continuous", DATATYPE="double")

    catalog = parse_catalog(_catalog(_block(**base), other, _block(**{**base, **changed})))

    assert catalog.conflicts == {"CER (mmol/L/h)": differing}
    assert "CER (mmol/L/h)" not in catalog.definitions
    assert catalog.occurrences["CER (mmol/L/h)"] == 2
    assert catalog.definitions["RQ"].name == "RQ"


def _block_lines(*lines: str) -> bytes:
    return (
        "\r\n".join(["START_VARIABLE_ID_VERSION_1", *lines, "END_VARIABLE_ID"]) + "\r\n"
    ).encode()


CER_FIELDS = (
    "KEY=CER (mmol/L/h)",
    "NAME=CER",
    "UNITS=mmol/L/h",
    "MODE=Continuous",
    "DATATYPE=double",
    "ROLE=PresentValue",
)


@pytest.mark.parametrize(
    ("repeat", "field", "values"),
    [
        ("NAME=OUR", "NAME", ["CER", "OUR"]),
        ("UNITS=mmol/h", "UNITS", ["mmol/L/h", "mmol/h"]),
        ("MODE=Discontinuous", "MODE", ["Continuous", "Discontinuous"]),
        ("DATATYPE=int", "DATATYPE", ["double", "int"]),
        ("ROLE=Property", "ROLE", ["PresentValue", "Property"]),
    ],
)
def test_a_defining_field_repeated_with_another_value_in_one_block_is_refused(
    repeat, field, values
):
    with pytest.raises(AmbrRefusal) as refused:
        parse_catalog(_catalog(_block_lines(*CER_FIELDS, repeat)))

    assert (refused.value.code, refused.value.context) == (
        "ambr_catalog_invalid",
        {"line": 3, "field": field, "values": values},
    )


def test_a_field_repeated_with_the_same_value_or_outside_the_defining_set_is_accepted():
    catalog = parse_catalog(
        _catalog(_block_lines(*CER_FIELDS, "UNITS=mmol/L/h", "DESCRIPTION=a", "DESCRIPTION=b"))
    )

    assert catalog.definitions["CER (mmol/L/h)"].units == "mmol/L/h"


def test_a_bare_line_outside_the_known_flags_is_refused_by_its_line_number():
    with pytest.raises(AmbrRefusal) as refused:
        parse_catalog(_catalog(_block_lines(*CER_FIELDS, "No present value", "Unknown flag")))

    assert (refused.value.code, refused.value.context) == (
        "ambr_catalog_invalid",
        {"line": 11, "text": "Unknown flag"},
    )


def test_a_catalog_line_longer_than_the_bound_is_refused(monkeypatch):
    monkeypatch.setattr(ambr_lines, "MAX_LINE_BYTES", 64)
    description = "DESCRIPTION=" + "x" * 53

    with pytest.raises(AmbrRefusal) as refused:
        parse_catalog(_catalog(_block_lines(*CER_FIELDS, description)))

    assert (refused.value.code, refused.value.context) == (
        "ambr_catalog_invalid",
        {"line": 10, "limit": 64},
    )
    assert parse_catalog(_catalog(_block_lines(*CER_FIELDS, description[:-1]))).definitions


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"Variable identifiers, Format Version 3.0\r\n", "ambr_catalog_format_unsupported"),
        (
            _catalog(b"START_VARIABLE_ID_VERSION_1\r\nKEY=pH (pH)\r\n"),
            "ambr_catalog_invalid",
        ),
        (_catalog(b"KEY=pH (pH)\r\n"), "ambr_catalog_invalid"),
        (_catalog(_block(NAME="pH")), "ambr_catalog_invalid"),
        (b"Variable identifiers, Format Version 2.0\r\n\xff\r\n", "ambr_catalog_invalid"),
    ],
)
def test_a_catalog_outside_format_2_grammar_is_refused(data, code):
    with pytest.raises(AmbrRefusal) as refused:
        parse_catalog(data)

    assert refused.value.code == code
