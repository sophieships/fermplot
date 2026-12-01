"""Reading a staged ambr250 station ZIP's channels before an upload names them."""

import json

import pytest

from app.core.ambr.options import plan_interpretation
from tests.upload_fixtures import _staged
from tests.upload_fixtures import previewing as previewing

pytestmark = pytest.mark.integration

PH, TEMPERATURE, DO = "pH (pH)", "Temperature (°C)", "DO (% air sat.)"
O2_FLOW = "Total O₂ flow (mL/min)"


def _channels(client, headers, staged_id):
    return client.get(f"/api/source-files/{staged_id}/ambr-channels", headers=headers)


def test_the_default_channels_are_the_ones_an_upload_without_channels_takes(
    previewing, client, ambr_station_zip
):
    archive = ambr_station_zip()
    staged_id = _staged(client, previewing, "station.zip", archive.read_bytes())

    response = _channels(client, previewing, staged_id)

    assert response.status_code == 200, response.text
    body = response.json()
    rows = {row["variable_key"]: row for row in body["channels"]}
    defaults = [row["variable_key"] for row in body["channels"] if row["default"]]
    planned = json.loads(plan_interpretation(archive, "UTC").options)["channels"]
    assert body["station"] == "B01"
    assert defaults == [PH, TEMPERATURE, DO]
    assert sorted(defaults) == planned
    assert rows[TEMPERATURE]["units"] == "°C"
    assert (rows["Temperature_SP (°C)"]["code"], rows["Temperature_SP (°C)"]["default"]) == (
        "ambr_channel_setpoint",
        False,
    )
    assert (rows[O2_FLOW]["code"], rows[O2_FLOW]["default"]) == (None, False)
    assert rows["Stir speed (rpm)"]["code"] == "ambr_channel_not_in_package"


def test_a_zip_without_the_catalog_is_refused_naming_it(previewing, client, ambr_station_zip):
    archive = ambr_station_zip({"VariableIdentifiers.txt": None})
    staged_id = _staged(client, previewing, "station.zip", archive.read_bytes())

    response = _channels(client, previewing, staged_id)

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert (detail["code"], detail["basename"]) == (
        "ambr_required_member_missing",
        "VariableIdentifiers.txt",
    )
