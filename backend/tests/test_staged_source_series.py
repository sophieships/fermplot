"""Listing the series a staged file holds under a profile that selects none (#2049)."""

import json
from uuid import uuid4

import pytest

from tests.delegated_fixtures import _bearer, _mint
from tests.delegated_fixtures import delegated as delegated
from tests.layout_profile_fixtures import HOURS, SERIES_KEY, document, value
from tests.upload_fixtures import _staged
from tests.upload_fixtures import previewing as previewing

pytestmark = pytest.mark.integration

PROFILE = document(["Time (h)", "Well", "OD 600"], [HOURS, SERIES_KEY, value()])


def _listed(client, headers, staged_id, profile=PROFILE):
    return client.post(
        f"/api/source-files/{staged_id}/series", json={"layout_profile": profile}, headers=headers
    )


def test_the_listing_names_each_well_in_file_order_or_the_cell_ingestion_refuses(
    previewing, client
):
    headers = previewing
    plate = b"Time (h),Well,OD 600\n0,B02,0.1\n0,A01,0.2\n1,B02,0.3\n1,A01,0.4\n1,C03,0.5\n"
    staged_id = _staged(client, headers, "plate.csv", plate)
    gap = _staged(client, headers, "gap.csv", b"Time (h),Well,OD 600\n0,A01,0.1\n1,,0.2\n")

    listed = _listed(client, headers, staged_id)
    refused = _listed(client, headers, gap)
    selected = _listed(client, headers, staged_id, {**PROFILE, "series": {"select": "A01"}})
    keyless = _listed(
        client, headers, staged_id, document(["Time (h)", "OD 600"], [HOURS, value()])
    )

    assert listed.status_code == 200, listed.text
    assert listed.json()["series"] == [
        {"label": "B02", "row_count": 2},
        {"label": "A01", "row_count": 2},
        {"label": "C03", "row_count": 1},
    ]
    assert listed.json()["refusal"] is None
    assert refused.status_code == 200, refused.text
    assert refused.json()["series"] == []
    refusal = refused.json()["refusal"]
    assert (refusal["code"], refusal["context"]["row"], refusal["context"]["column"]) == (
        "layout_series_key_missing",
        3,
        "Well",
    )
    for invalid in (selected, keyless):
        assert invalid.status_code == 422, invalid.text
        assert invalid.json()["detail"]["code"] == "layout_profile_invalid"


def test_the_listing_is_denied_to_a_delegated_credential(delegated):
    client, _ = delegated
    secret, _ = _mint(client)

    denied = client.post(
        f"/api/source-files/{uuid4()}/series",
        headers={**_bearer(secret), "Content-Type": "application/json"},
        content=json.dumps({"layout_profile": PROFILE}),
    )

    assert denied.status_code == 403
    assert denied.json()["detail"] == {"code": "delegated_route_denied"}
