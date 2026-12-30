"""Replay and reversal keep a value correction off a column now on another metric or unit."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.test_curation_orphan_replay import _orphan_event
from tests.test_curation_reprocess import _point, _remap_column, _upload_and_ingest
from tests.test_point_override_writes import PH, Curation, _curated, _overrides

TO_TEMPERATURE = "The third column is a temperature probe"


@pytest.fixture
def ingested(requires_postgres, client, monkeypatch, tmp_path: Path):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    return payload["data_source_id"], Curation(client, monkeypatch)


@pytest.mark.integration
def test_remap_orphans_a_value_edit_of_the_column_and_keeps_its_quality_mark(ingested):
    source_id, curation = ingested
    edit_id = curation.edit(_point(source_id, PH, 0), 7.4)
    mark_id = curation.mark("mark-suspect", _point(source_id, PH, 1))

    _remap_column(source_id, TO_TEMPERATURE)

    assert _orphan_event(edit_id)["orphan_reason"] == "channel_changed"
    assert _overrides(edit_id) == []
    assert _curated(source_id, PH, 0)[1] == 7.0
    assert _overrides(mark_id) == [(source_id, PH, 1, "suspect", None)]


@pytest.mark.integration
def test_remap_replays_the_reversal_of_a_value_edit_without_an_override(ingested):
    source_id, curation = ingested
    edit_id = curation.edit(_point(source_id, PH, 0), 7.4)
    reversal_id = curation.reverse(edit_id)
    assert _curated(source_id, PH, 0)[1] == 7.0

    remap = _remap_column(source_id, TO_TEMPERATURE)

    after_state = remap.after_state
    assert after_state is not None
    assert after_state["reprocess_job"]["curation_replay"] == {
        "replayed_action_ids": [reversal_id],
        "orphaned_action_ids": [],
    }
    assert _curated(source_id, PH, 0)[1] == 7.0
    assert _overrides(reversal_id) == []


@pytest.mark.integration
def test_reversing_an_edit_orphaned_by_a_remap_restores_no_value_on_the_new_metric(ingested):
    source_id, curation = ingested
    edit_id = curation.edit(_point(source_id, PH, 0), 7.4)
    _remap_column(source_id, TO_TEMPERATURE)
    remapped = _curated(source_id, PH, 0)

    reversal_id = curation.reverse(edit_id)

    assert _overrides(reversal_id) == []
    assert _curated(source_id, PH, 0) == remapped
