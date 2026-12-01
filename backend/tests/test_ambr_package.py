"""Bounded intake of an uploaded ambr250 station ZIP."""

import zipfile

import pytest

from app.core.ambr import package as station_package
from app.core.ambr.options import plan_interpretation
from app.core.ambr.package import StationPackage
from app.core.ambr.refusal import AmbrRefusal

HISTORY = "\ufeffPEGASUS_TIMESERIES_FILE_003\r\nObjectKey,B01\r\nVariableKey,RQ\r\n".encode()


def _refusal(path) -> AmbrRefusal:
    with pytest.raises(AmbrRefusal) as refused:
        plan_interpretation(path, "UTC")
    return refused.value


def _zip(tmp_path, entries) -> str:
    path = tmp_path / "crafted.zip"
    with zipfile.ZipFile(path, "w") as archive:
        for info, data in entries:
            archive.writestr(info, data)
    return str(path)


def test_the_fixture_station_opens_with_one_station_and_every_history(ambr_station_zip):
    with StationPackage(ambr_station_zip()) as package:
        assert package.station == "B01"
        assert package.catalog_path == "VariableIdentifiers.txt"
        assert package.experiment_path == "ambr250 Experiment.txt"
        assert {path: member.header.variable_key for path, member in package.histories.items()} == {
            "01/DO (% air sat.) A3989317B910D16E95FF83D48979CF4B0286F75A.all.csv": (
                "DO (% air sat.)"
            ),
            "01/Temperature ( deg C) 723D3D8724C9547CED46278DE940191323BD8CAE.all.csv": (
                "Temperature (°C)"
            ),
            "01/Temperature_SP ( deg C) E20959AB85352891AED04410678C3502D18D49D0.all.csv": (
                "Temperature_SP (°C)"
            ),
            "01/Total O2 flow (mL per min) 80C5564376117D552313A2202A5898A383B6034A.all.csv": (
                "Total O₂ flow (mL/min)"
            ),
            "01/pH (pH) 2622D5774C5568A15FF2F5CFC4E07FD0D67ED78D.all.csv": "pH (pH)",
        }


@pytest.mark.parametrize(
    "member",
    ["../RQ.all.csv", "/RQ.all.csv", "01/../../RQ.all.csv", "01\\RQ.all.csv", "C:/RQ.all.csv"],
)
def test_a_member_path_that_escapes_the_archive_is_refused(ambr_station_zip, member):
    refusal = _refusal(ambr_station_zip({member: HISTORY}))

    assert (refusal.code, refusal.context) == ("ambr_zip_member_path_invalid", {"member": member})


def test_a_symbolic_link_member_is_refused(tmp_path):
    link = zipfile.ZipInfo("01/RQ.all.csv")
    link.external_attr = 0o120777 << 16
    path = _zip(tmp_path, [(link, b"../../etc/passwd")])

    assert _refusal(path).code == "ambr_zip_member_symlink"


def test_an_encrypted_member_is_refused(tmp_path):
    path = tmp_path / "crafted.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("01/RQ.all.csv", HISTORY)
    data = bytearray(path.read_bytes())
    for signature, flag_offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        data[data.index(signature) + flag_offset] |= 0x1
    path.write_bytes(bytes(data))

    assert _refusal(path).code == "ambr_zip_member_encrypted"


def test_a_repeated_member_name_is_refused(tmp_path):
    with pytest.warns(UserWarning, match="Duplicate name"):
        path = _zip(tmp_path, [("01/RQ.all.csv", HISTORY), ("01/RQ.all.csv", HISTORY)])

    refusal = _refusal(path)

    assert (refusal.code, refusal.context) == (
        "ambr_zip_member_duplicate",
        {"member": "01/RQ.all.csv"},
    )


def test_declared_expansion_past_the_bound_is_refused(ambr_station_zip, monkeypatch):
    monkeypatch.setattr(station_package, "MAX_EXPANDED_BYTES", 50_000)

    refusal = _refusal(ambr_station_zip())

    assert refusal.code == "ambr_zip_too_large"
    assert refusal.context == {"expanded_bytes": 102_125, "limit": 50_000}


def test_a_member_longer_than_its_declared_size_is_refused(ambr_station_zip):
    member = "01/DO (% air sat.) A3989317B910D16E95FF83D48979CF4B0286F75A.all.csv"
    rows = "".join(f"2020-02-26T02:{i // 60:02}:{i % 60:02}.0000000,{i}\r\n" for i in range(3600))
    content = HISTORY.replace(b"VariableKey,RQ", b"VariableKey,DO (% air sat.)") + rows.encode()
    path = ambr_station_zip({member: content})
    data = bytearray(path.read_bytes())
    entry = data.index(b"PK\x01\x02")
    while data[entry + 46 : entry + 46 + len(member.encode())] != member.encode():
        entry = data.index(b"PK\x01\x02", entry + 4)
    data[entry + 24 : entry + 28] = (len(content) - 10_000).to_bytes(4, "little")
    path.write_bytes(bytes(data))

    refusal = _refusal(path)

    assert (refusal.code, refusal.context) == ("ambr_zip_invalid", {"member": member})


def test_more_members_than_the_bound_is_refused(ambr_station_zip, monkeypatch):
    monkeypatch.setattr(station_package, "MAX_MEMBERS", 6)

    refusal = _refusal(ambr_station_zip())

    assert (refusal.code, refusal.context) == (
        "ambr_zip_too_many_members",
        {"members": 7, "limit": 6},
    )


@pytest.mark.parametrize(
    ("changes", "code", "context"),
    [
        (
            {"VariableIdentifiers.txt": None},
            "ambr_required_member_missing",
            {"basename": "VariableIdentifiers.txt"},
        ),
        (
            {"ambr250 Experiment.txt": None},
            "ambr_required_member_missing",
            {"basename": "ambr250 Experiment.txt"},
        ),
        (
            {"copy/VariableIdentifiers.txt": b""},
            "ambr_required_member_duplicate",
            {
                "basename": "VariableIdentifiers.txt",
                "members": ["VariableIdentifiers.txt", "copy/VariableIdentifiers.txt"],
            },
        ),
    ],
)
def test_the_catalog_and_experiment_file_must_each_appear_once(
    ambr_station_zip, changes, code, context
):
    refusal = _refusal(ambr_station_zip(changes))

    assert (refusal.code, refusal.context) == (code, context)


def test_histories_from_two_stations_are_refused(ambr_station_zip):
    other = HISTORY.replace(b"ObjectKey,B01", b"ObjectKey,B02")

    refusal = _refusal(ambr_station_zip({"02/RQ.all.csv": other}))

    assert refusal.code == "ambr_station_mismatch"
    assert refusal.context["stations"]["B02"] == ["02/RQ.all.csv"]


@pytest.mark.parametrize(
    "history",
    [
        b"PEGASUS_TIMESERIES_FILE_002\r\nObjectKey,B01\r\nVariableKey,RQ\r\n",
        b"PEGASUS_TIMESERIES_FILE_003\r\nStation,B01\r\nVariableKey,RQ\r\n",
        b"PEGASUS_TIMESERIES_FILE_003\r\nObjectKey,B01\r\n",
    ],
)
def test_a_history_member_with_other_framing_is_refused(ambr_station_zip, history):
    refusal = _refusal(ambr_station_zip({"01/RQ.all.csv": history}))

    assert refusal.code == "ambr_history_format_unsupported"
    assert refusal.context["member"] == "01/RQ.all.csv"


def test_an_upload_that_is_not_a_zip_is_refused(tmp_path):
    path = tmp_path / "station.zip"
    path.write_bytes(b"Timestamp,pH\r\n")

    assert _refusal(path).code == "ambr_zip_invalid"


def test_a_member_name_flagged_utf8_that_does_not_decode_is_refused(ambr_station_zip):
    path = ambr_station_zip()
    data = bytearray(path.read_bytes())
    entry = data.index(b"PK\x01\x02")
    data[entry + 9] |= 0x08
    data[entry + 46] = 0xFF
    path.write_bytes(bytes(data))

    assert _refusal(path).code == "ambr_zip_invalid"


def test_members_other_than_catalog_experiment_and_histories_are_ignored(ambr_station_zip):
    plain = plan_interpretation(ambr_station_zip(), "UTC")
    extra = plan_interpretation(
        ambr_station_zip({"01/StepStates.csv": b"x", "01/.DS_Store": b"\x00"}), "UTC"
    )

    assert extra.options == plain.options
