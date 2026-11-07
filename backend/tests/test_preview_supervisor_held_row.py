"""A preview supervisor keeps watching a child while another session holds its row."""

import os
from concurrent.futures import ThreadPoolExecutor
from time import sleep

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import ScientificPreviewAttempt
from app.workers import preview_supervisor
from app.workers.attempt_updates import CONTROL_LOCK_TIMEOUT_MS
from app.workers.preview_supervisor import PreviewSupervisor
from tests.preview_fixtures import _admit, previewable as previewable
from tests.response_containment_fixtures import _until, scripted_child
from tests.response_fixtures import HOST, responses as responses

pytestmark = pytest.mark.integration


def test_a_held_preview_row_skips_the_beat_and_keeps_the_childs_outcome(
    previewable, monkeypatch, tmp_path
):
    _admit(previewable)
    with scripted_child(monkeypatch, preview_supervisor) as (go, child_output):
        supervisor = PreviewSupervisor(previewable.engine, host=HOST, storage_root=tmp_path)
        with ThreadPoolExecutor(max_workers=1) as workers:
            supervised = workers.submit(supervisor.run_once)
            _until(go.is_set, supervised)
            with Session(previewable.engine) as holder:
                holder.execute(select(ScientificPreviewAttempt.id).with_for_update()).scalar_one()
                sleep(CONTROL_LOCK_TIMEOUT_MS / 1000 + 0.5)
                assert not supervised.done()
                holder.commit()
            os.write(child_output, b'{"outcome":"refused","code":"preview_input_limit"}\n')
            assert supervised.result(timeout=30) is True
    with Session(previewable.engine) as db:
        preview = db.scalars(select(ScientificPreviewAttempt)).one()
    assert preview.terminal_reason == "preview_input_limit"
    assert preview.released_at is not None
