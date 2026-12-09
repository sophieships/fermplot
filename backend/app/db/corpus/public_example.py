"""Load the reviewed public workbook through the upload and ingestion path."""

from __future__ import annotations

import json
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from urllib.request import urlopen
from uuid import UUID, uuid4

from fastapi import UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.api.upload_files import (
    StagedUpload,
    StreamedUpload,
    cleanup_upload_file,
    new_uploaded_file,
    promote_upload,
    publish_uploaded_file,
)
from app.api.upload_sources import create_run_and_datasource, stage_upload_audits
from app.core.demo_access import PUBLIC_EXAMPLE_SLUG, demo_user_email
from app.core.digests import UTF8_COMPACT, canonical_bytes, sha256_hex
from app.core.profiled_table import ProfiledTableProducer, profiled_interpretation
from app.core.run_status import RunStatus
from app.db.corpus.workspace_lock import workspace_corpus_lock
from app.db.ensure_demo_user import ensure_demo_user
from app.models.domain import (
    DataSource,
    IngestionJob,
    Run,
    StagedSourceFile,
    UploadedFile,
    Workspace,
)
from app.schemas.dataset_citation import DatasetCitation
from app.schemas.profile_library import LibraryProfile
from app.services.audit_context import AuditContext
from app.services.channel_rules import Rules
from app.services.command_transactions import execute_bounded_command
from app.services.ingestion_pipeline import IngestionPipeline
from app.services.profile_library import resolve_catalogue_rules
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.run_status_moves import publish_run_status
from app.services.source_file_preview import describe_profile_read
from app.services.source_profile_examples import Example
from app.services.source_profiles import install_reviewed_profile
from app.services.upload_storage import (
    MAX_FILE_SIZE,
    resolve_upload_path,
    resolve_upload_storage_dir,
)

PINNED_FILE = "21-ambr250-mucic/Tamminen2022_ambr_online_offline_data.xlsx"
MANIFEST = Path(__file__).resolve().parents[3] / "scripts" / "intake_public_set.jsonl"
REVIEWED_LAYOUT = Path(__file__).with_name("public_example_layout.json")
WORKSPACE_NAME = "Public example"
AUDIT = AuditContext(actor_name="load_public_example", source="system")


class WorkbookPin(BaseModel):
    """The manifest fields that identify and verify the published workbook."""

    file: str
    source_url: str
    deposit: str
    licence: str
    bytes: int = Field(gt=0, le=MAX_FILE_SIZE)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


def _pinned_workbook(pin: WorkbookPin, cache: Path) -> Path:
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / f"{pin.sha256}.xlsx"
    cached = path.exists()
    if cached:
        with path.open("rb") as handle:
            content = handle.read(pin.bytes + 1)
    else:
        with urlopen(pin.source_url, timeout=60) as response:
            content = response.read(pin.bytes + 1)
    digest = sha256_hex(content)
    if digest != pin.sha256 or len(content) != pin.bytes:
        raise ValueError(
            f"{pin.file}: expected {pin.bytes} bytes and SHA-256 {pin.sha256}, "
            f"got {'at least ' if len(content) > pin.bytes else ''}{len(content)} bytes "
            f"and SHA-256 {digest}"
        )
    if not cached:
        with TemporaryDirectory(dir=cache) as temp_dir:
            temporary = Path(temp_dir) / path.name
            temporary.write_bytes(content)
            temporary.replace(path)
    print(f"{'Cache' if cached else 'Download'} verified: {pin.bytes} bytes, SHA-256 {digest}")
    return path


def _profiles(reviewed: dict[str, Any]) -> dict[str, LibraryProfile]:
    layout = reviewed["layout"]
    return {
        sheet: LibraryProfile.model_validate_json(
            canonical_bytes(
                {
                    "layout": {
                        **layout,
                        "container": {**layout["container"], "sheet": sheet},
                        "header": {
                            "find": [
                                name.format(vessel=vessel, separator=separator)
                                for name in layout["header"]["find"]
                            ]
                        },
                    },
                    "channels": {
                        name.format(vessel=vessel): rule
                        for name, rule in reviewed["channels"].items()
                    },
                },
                UTF8_COMPACT,
            )
        )
        for sheet, (vessel, separator) in reviewed["sheets"].items()
    }


def _review_evidence(
    db: Session, workbook: Path, checksum: str, profiles: dict[str, LibraryProfile]
) -> dict[str, tuple[Rules, Example]]:
    evidence: dict[str, tuple[Rules, Example]] = {}
    row = StagedSourceFile(id=uuid4(), sha256=checksum)
    for sheet, profile in profiles.items():
        layout = profile.layout
        result = ProfiledTableProducer(profiled_interpretation(layout, None)).parse_to_raw(
            str(workbook), expected_checksum=checksum
        )
        if not result["success"]:
            raise ValueError(f"{sheet}: {result['error_code']}: {result['error_context']}")
        rules = resolve_catalogue_rules(db, profile.channels)
        read = describe_profile_read(db, row, layout, None, rules, result)
        unreviewed = [
            item.channel
            for item in read.preview.series
            if item.withheld == "unit_evidence_unreviewed"
        ]
        if unreviewed:
            names = ", ".join(unreviewed)
            raise ValueError(f"{sheet}: Apply the canonical unit plans before loading {names}")
        evidence[sheet] = (
            rules,
            Example(
                checksum,
                None,
                read.preview.preview_digest,
                read.preview.refusal,
                read.layout_signature,
            ),
        )
    return evidence


def _workspace_id(db: Session, citation: DatasetCitation) -> UUID:
    record = citation.model_dump(mode="json")
    db.execute(
        insert(Workspace)
        .values(slug=PUBLIC_EXAMPLE_SLUG, name=WORKSPACE_NAME, dataset_citation=record)
        .on_conflict_do_nothing(index_elements=[Workspace.slug])
    )
    workspace = db.scalars(select(Workspace).where(Workspace.slug == PUBLIC_EXAMPLE_SLUG)).one()
    if workspace.status != "active" or workspace.dataset_citation != record:
        raise ValueError("The public example workspace is inactive or has different attribution")
    return workspace.id


def _existing_sources(
    db: Session,
    workspace_id: UUID,
    pin: WorkbookPin,
    profiles: dict[str, LibraryProfile],
) -> dict[str, UUID]:
    rows = db.execute(
        select(Run.name, DataSource.checksum, DataSource.interpretation_fingerprint, DataSource.id)
        .join(DataSource, DataSource.run_id == Run.id)
        .where(Run.workspace_id == workspace_id)
    ).all()
    if rows and (
        len(rows) != len(profiles)
        or {name for name, *_ in rows} != profiles.keys()
        or any(
            checksum != pin.sha256
            or fingerprint != profiled_interpretation(profiles[name].layout, None).fingerprint
            for name, checksum, fingerprint, _ in rows
        )
    ):
        raise ValueError("The public example workspace holds a different set of workbook sources")
    return {name: source_id for name, _, _, source_id in rows}


def _stage_workbook(
    db: Session,
    workspace_id: UUID,
    pin: WorkbookPin,
    workbook: Path,
    profiles: dict[str, LibraryProfile],
    storage: Path,
) -> dict[str, UUID]:
    evidence = _review_evidence(db, workbook, pin.sha256, profiles)
    db.rollback()
    file_id = str(uuid4())
    filename = Path(pin.file).name
    stored: Path | None = None

    def publish(streamed: StreamedUpload) -> tuple[dict[str, UUID], Path]:
        if streamed.checksum != pin.sha256:
            raise ValueError(f"{filename}: expected SHA-256 {pin.sha256}, got {streamed.checksum}")
        staged = StagedUpload(
            file_id=file_id,
            path=streamed.path,
            checksum=streamed.checksum,
            safe_name=filename,
            file_kind="timeseries",
            source_kind="timeseries",
            storage_root=storage,
            interpretation=profiled_interpretation(next(iter(profiles.values())).layout, None),
            created_paths=streamed.created_paths,
        )

        def queue(_deadline: float) -> dict[str, UUID]:
            nonlocal stored
            uploaded = new_uploaded_file(db, staged, workspace_id, None)
            uploaded.upload_metadata = {
                "file_kind": "timeseries",
                "deposit": pin.deposit,
                "source_url": pin.source_url,
                "sha256": pin.sha256,
            }
            stored = publish_uploaded_file(staged, uploaded)
            sources = {}
            for sheet, profile in profiles.items():
                rules, example = evidence[sheet]
                revision_id = install_reviewed_profile(
                    db,
                    workspace_id=workspace_id,
                    audit=AUDIT,
                    name=sheet,
                    layout=profile.layout,
                    rules=rules,
                    example=example,
                )
                _, source = create_run_and_datasource(
                    db,
                    safe_name=filename,
                    interpretation=profiled_interpretation(profile.layout, None),
                    uploaded_file=uploaded,
                    checksum=pin.sha256,
                    workspace_id=workspace_id,
                    source_kind=staged.source_kind,
                    source_profile_revision_id=revision_id,
                    run_name=sheet,
                    source_id=uuid4(),
                )
                sources[sheet] = source.id
            return sources

        try:
            sources = execute_bounded_command(db, queue)
        except BaseException:
            if db.get(UploadedFile, UUID(file_id)) is None:
                cleanup_upload_file(stored, workspace_id, file_id, storage)
            raise
        assert stored is not None
        return sources, stored

    with workbook.open("rb") as handle:
        return promote_upload(
            db,
            file=UploadFile(handle, filename=filename, size=pin.bytes),
            file_id=file_id,
            workspace_id=workspace_id,
            staged_source=None,
            storage_root=storage,
            max_bytes=MAX_FILE_SIZE,
            queue=publish,
        )


def _ingest_source(db: Session, source_id: UUID, storage: Path, _deadline: float) -> IngestionJob:
    source = db.get_one(DataSource, source_id)
    run = db.get_one(Run, source.run_id)
    uploaded = db.get_one(UploadedFile, source.uploaded_file_id)
    assert uploaded.file_path is not None
    assert source.checksum is not None
    path = resolve_upload_path(uploaded.file_path, storage_root=storage)
    job = IngestionPipeline(db).run(
        file_path=str(path),
        data_source_id=str(source.id),
        run_id=str(run.id),
        timezone=None,
        actor=AUDIT.actor_name,
        ctx=AUDIT,
        workspace_id=source.workspace_id,
    )
    if job.status != "completed":
        raise RuntimeError(f"{run.name}: ingestion {job.status}: {job.error_message}")
    if not publish_run_status(db, run, AUDIT, source=RunStatus.DRAFT, target=RunStatus.COMPLETED):
        raise RuntimeError(f"{run.name}: ingestion produced no curated generation")
    bump_run_data_revisions(db, workspace_id=source.workspace_id, run_ids=[run.id])
    stage_upload_audits(
        db,
        ctx=AUDIT,
        workspace_id=source.workspace_id,
        run=run,
        new_run=True,
        uploaded_file=uploaded,
        data_source=source,
        job=job,
        checksum=source.checksum,
    )
    return job


def load_public_example(
    db: Session,
    *,
    manifest: Path = MANIFEST,
    layout_path: Path = REVIEWED_LAYOUT,
) -> UUID:
    """Verify the pinned workbook, ingest its run sheets, and grant demo viewer access."""
    with manifest.open() as entries:
        (entry,) = [item for line in entries if (item := json.loads(line))["file"] == PINNED_FILE]
    pin = WorkbookPin.model_validate(entry)
    storage = resolve_upload_storage_dir()
    workbook = _pinned_workbook(pin, storage.parent / "public-corpus")
    reviewed = json.loads(layout_path.read_text())
    citation = DatasetCitation(**reviewed["citation"], license=pin.licence.replace("-", " "))
    profiles = _profiles(reviewed)
    workspace_id = execute_bounded_command(db, lambda _: _workspace_id(db, citation))
    with workspace_corpus_lock(db, workspace_id):
        sources = _existing_sources(db, workspace_id, pin, profiles)
        db.rollback()
        created = 0
        if not sources:
            sources = _stage_workbook(db, workspace_id, pin, workbook, profiles, storage)
            created = len(sources)

        ingested = 0
        for sheet, source_id in sources.items():
            job = db.scalars(
                select(IngestionJob).where(
                    IngestionJob.data_source_id == source_id, IngestionJob.status == "completed"
                )
            ).first()
            if job is None:
                print(f"{sheet}: ingesting", flush=True)
                job = execute_bounded_command(db, partial(_ingest_source, db, source_id, storage))
                ingested += 1
            assert job.step_details is not None
            parsed = job.step_details["parse"]
            curated = job.step_details["curate"]["rows_curated"]
            print(
                f"{sheet}: {parsed['total_rows']} worksheet rows, "
                f"{parsed['rows_parsed']} records, {curated} curated"
            )
            db.rollback()

        source = db.get_one(DataSource, next(iter(sources.values())))
        uploaded = db.get_one(UploadedFile, source.uploaded_file_id)
        if uploaded.status != "completed":
            execute_bounded_command(db, lambda _: setattr(uploaded, "status", "completed"))
        email = demo_user_email()
        if email is not None:
            ensure_demo_user(db, email=email, workspace_slug=PUBLIC_EXAMPLE_SLUG)
        print(f"{WORKSPACE_NAME}: {len(sources)} runs, {created} created, {ingested} ingested")
    return workspace_id


def main() -> None:
    """Load the public example into the configured database."""
    from app.db.database import SessionLocal

    with SessionLocal() as db:
        load_public_example(db)


if __name__ == "__main__":
    main()
