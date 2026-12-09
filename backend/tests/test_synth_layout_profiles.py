"""A later file of every generated layout ingests, unasked, under the revision reviewed on the first."""

import json
from uuid import UUID

import pytest
from sqlalchemy.orm import Session

from app.core.layout_profile.grammar import canonical_json
from app.db.database import engine
from app.models.domain import DataSource, IngestionJob, SourceProfileRevision
from scripts.synth_data.layouts import Layout, answers, files
from scripts.synth_data.run_table import RunTable
from tests.synth_layout_fixtures import filename, twin_files
from tests.synth_layout_fixtures import preview as preview
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import (
    _approved_revision,
    _ingest,
    _staged,
    metric_rule,
)
from tests.upload_fixtures import (
    previewing as previewing,
)
from tests.upload_fixtures import (
    profiling as profiling,
)

pytestmark = [pytest.mark.synth, pytest.mark.integration]


def _rules(layout: Layout, run: RunTable) -> dict[str, dict[str, str]]:
    """Bind a channel the resolver cannot name.

    Side-by-side vessels name each by its run; stacked blocks name each by its vessel.
    """
    if layout is Layout.VESSELS_SIDE_BY_SIDE:
        return {f"Temperature {run.name} (C)": metric_rule("temperature", "C")}
    if layout is Layout.VESSEL_BLOCKS:
        return {"Unit 1.Temperature.PV [°C]": metric_rule("temperature", "C")}
    if layout is Layout.VENDOR:
        return {"Sampled Volume.PV [L]": metric_rule("sampled_volume", "L")}
    return {}


def _ingested(job_id: str, revision_id: str) -> tuple[str, str | None, str | None]:
    with Session(engine) as db:
        job = db.get_one(IngestionJob, UUID(job_id))
        source = db.get_one(DataSource, job.data_source_id)
        revision = db.get_one(SourceProfileRevision, UUID(revision_id))
        return job.status, source.layout_fingerprint, revision.layout_fingerprint


@pytest.mark.parametrize("layout", list(Layout))
def test_a_twin_file_matches_its_reviewed_revision_exactly_and_ingests_under_it(
    profiling, client, preview: list[RunTable], layout: Layout
) -> None:
    headers = profiling.session()
    held = files(preview, layout)[0]
    first, second = twin_files(held, layout)
    answer = answers(held, layout)[0]
    profile_id, revision_id = _approved_revision(
        client,
        headers,
        _staged(client, headers, filename(layout), first),
        json.loads(canonical_json(answer.profile)),
        timezone=answer.timezone,
        channels=_rules(layout, answer.run),
    )
    later = _staged(client, headers, filename(layout), second)

    inspection = client.get(f"/api/source-files/{later}/inspection", headers=headers).json()
    form = {
        "timezone": answer.timezone or "UTC",
        "staged_file_id": later,
        "source_profile_revision_id": revision_id,
    }
    upload = client.post(
        "/api/upload",
        files={name: (None, value) for name, value in form.items()},
        headers=keyed(headers),
    )
    assert upload.status_code == 202, upload.text
    _ingest()

    assert [(row["kind"], row["profile"]["id"]) for row in inspection["matches"]] == [
        ("exact", profile_id)
    ]
    status, ingested, reviewed = _ingested(upload.json()["job_id"], revision_id)
    assert status == "completed"
    assert inspection["layout_fingerprint"] == reviewed == ingested
