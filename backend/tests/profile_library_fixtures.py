"""Shared requests for profile library tests."""

from tests.unit_resolution_support import keyed

CHIBIO = "chibio-40-columns"
LIBRARY = "/api/source-profiles/library"


def import_library_profile(client, headers, staged_id, entry_id=CHIBIO, **fields):
    """Import a library entry as a profile proposal using a staged example."""
    return client.post(
        f"{LIBRARY}/{entry_id}/import",
        json={"source_file_id": staged_id, "timezone": "UTC", **fields},
        headers=keyed(headers),
    )
