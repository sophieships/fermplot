"""Assay files imported into one run through the public upload route."""

from tests.unit_resolution_support import ingest


def _upload_assays(client, auth, run_id, rows):
    job = ingest(
        client,
        auth,
        "comparison-assays.csv",
        "sample_code,sample_name,sample_time_hours,analyte,value,unit,quality\n" + rows,
        run_id,
        file_kind="assay",
    )
    assert job["status"] == "completed", job
