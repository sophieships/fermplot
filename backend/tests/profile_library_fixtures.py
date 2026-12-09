"""Shared requests for profile library tests."""

from app.core.layout_profile import LayoutProfile, list_series, select_series
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import _decide, _profile, _staged

CHIBIO = "chibio-40-columns"
VI_CELL_BLU = "vi-cell-blu"
LIBRARY = "/api/source-profiles/library"


def import_library_profile(client, headers, staged_id, entry_id=CHIBIO, **fields):
    """Import a library entry as a profile proposal using a staged example."""
    return client.post(
        f"{LIBRARY}/{entry_id}/import",
        json={"source_file_id": staged_id, "timezone": "UTC", **fields},
        headers=keyed(headers),
    )


def skeleton_layout(content: bytes, layout: LayoutProfile) -> LayoutProfile:
    if layout.target == "samples" and layout.series is None and layout.positions("series_key"):
        (first, _), *_ = list_series(content, layout)
        return select_series(layout, first)
    return layout


def approve_library_profile(
    client,
    headers,
    entry_id,
    filename,
    content,
    *,
    timezone="UTC",
    series=None,
    before_approval=None,
):
    staged_id = _staged(client, headers, filename, content)
    selection = {} if series is None else {"series": {"select": series}}
    imported = import_library_profile(
        client, headers, staged_id, entry_id, timezone=timezone, **selection
    )
    assert imported.status_code == 201, imported.text
    profile_id = imported.json()["result"]["id"]
    profile = _profile(client, headers, profile_id)
    revision = profile["revisions"][0]
    assert revision["state"] == "proposed"
    if before_approval is not None:
        before_approval(profile, revision)
    approved = _decide(
        client,
        headers,
        profile_id,
        revision["id"],
        preview_digest=revision["preview_digest"],
        source_file_id=staged_id,
    )
    assert approved.status_code == 200, approved.text
    return staged_id, revision["id"]
