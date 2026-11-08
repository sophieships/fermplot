"""Screening digests keep the bytes a commit request and a published batch name."""

import contextlib
from types import SimpleNamespace

import pytest

from app.core.source_interpretation import SourceInterpretation
from app.models.screening import ScreeningImportMode, ScreeningImportState, ScreeningPlateFormat
from app.services import screening_publish
from app.services.screening_csv import (
    ScreeningColumnMapping,
    ScreeningMapping,
    parse_screening_csv,
)
from app.services.screening_culture import PublicationInputs
from tests.test_stored_digests import IDENTITY

pytestmark = pytest.mark.core


SCREENING_CSV = "plate_key,well,sample_code,od600\nP1,a1,S-µ,0.42\nP1,A01,S-2,1e20\n"


def test_a_screening_manifest_digest_is_unchanged():
    mapping = ScreeningMapping(
        mode=ScreeningImportMode.CULTURE_ENDPOINT,
        plate_format=ScreeningPlateFormat.PLATE_96,
        columns=(ScreeningColumnMapping("od600", IDENTITY, None),),
    )
    manifest = parse_screening_csv(
        SCREENING_CSV.encode(), mapping,
        interpretation=SourceInterpretation(kind="assay", timezone=None),
    )
    assert manifest.file_sha256 == (
        "94400f4645dedfb8c23f3e1eca93748f0b4edccca7b3d9213f3a2915b3cb94ff"
    )
    assert manifest.digest == (
        "6360eeea6a16542d7dd1a4ee571ccf68201e6c746e8547630bc397cd3370427c"
    )


class _PublishingBatch:
    """Answers the publication's final state read with a running batch."""

    no_autoflush = contextlib.nullcontext()

    def execute(self, statement):
        return SimpleNamespace(scalar_one=lambda: ScreeningImportState.RUNNING)

    def flush(self):
        pass


def test_a_screening_result_digest_is_unchanged(monkeypatch):
    row = SimpleNamespace(observations=(None, None))
    inputs = PublicationInputs(
        manifest=SimpleNamespace(rows=(row,)), mapping=None,
        items={2: SimpleNamespace(plate_key="P-µ", well="A01")}, actor=None,
    )
    published = {2: {"run_id": IDENTITY, "sample_id": IDENTITY, "acquisition_id": IDENTITY,
                     "data_source_id": IDENTITY}}
    for name, value in {
        "revalidate": lambda db, batch: inputs,
        "load_unit_resolver": lambda db: None,
        "read_catalog_epoch": lambda db: 3,
        "unit_evidence_fingerprints": lambda db: {},
        "_metrics": lambda db, mapping: {},
        "_publish_sample_assay": lambda *args: (published, [IDENTITY], {"µ": [-0.0, 1e20]}),
        "bump_run_data_revisions": lambda db, **scope: [
            SimpleNamespace(run_id=IDENTITY, data_revision=4)
        ],
        "fence_catalog_epoch": lambda db, epoch: None,
        "database_now": lambda db: None,
        "stage_required_audit": lambda db, **event: None,
        "_live_authority": lambda db, batch: None,
        "_release_attempt": lambda db, attempt, now: None,
    }.items():
        monkeypatch.setattr(screening_publish, name, value)
    batch = SimpleNamespace(
        id=IDENTITY, experiment_id=IDENTITY, workspace_id=IDENTITY, actor_name="µ",
        mode="sample_assay", file_sha256="a" * 64, mapping_digest="b" * 64,
        manifest_digest="c" * 64, parser_version="screening-csv-v1", control_revision=1,
    )
    screening_publish.publish_batch(_PublishingBatch(), batch, SimpleNamespace(token=IDENTITY))
    assert batch.result_digest == (
        "662eb2af72f83a8a0831d645b7c4b53f9a0a70882746057f5d1da046f7a7851d"
    )
