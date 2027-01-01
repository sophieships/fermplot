"""Bounded Workspace Bundle ZIP export service."""

from __future__ import annotations

import json
import logging
import re
import tempfile
import zipfile
from collections.abc import Buffer, Iterator
from dataclasses import dataclass
from itertools import chain
from pathlib import Path
from typing import IO, Literal
from typing import cast as type_cast
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import active_workspace
from app.core.clock import utc_now
from app.core.digests import Sha256Stream
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import AuditLog, Experiment, MeasurementChannel, Run, Workspace
from app.portable.fermplot.workspace_bundle_models import (
    ASSAYS_HEADER,
    AUDIT_MEMBER,
    ENDPOINTS_HEADER,
    EVENTS_HEADER,
    MANIFEST_MEMBER,
    PHASES_HEADER,
    RUN_BUNDLE_FORMAT_VERSION,
    SAMPLES_HEADER,
    TIMESERIES_HEADER,
    WORKSPACE_BUNDLE_FORMAT_VERSION,
    WORKSPACE_BUNDLE_MAX_BYTES,
    WORKSPACE_MEMBER,
    WorkspaceBundleCounts,
    WorkspaceBundleIncludedSource,
    WorkspaceBundleManifest,
    WorkspaceBundleMember,
    WorkspaceBundleOmittedSource,
    WorkspaceBundleWorkspaceRef,
    WorkspaceExportScope,
)
from app.portable.fermplot.workspace_bundle_schemas import bundle_json_schemas
from app.schemas.auth import Principal
from app.services import endpoint_readings
from app.services.audit import AUDIT_EXPORT_FIELDS, audit_log_export_payload
from app.services.notes import export_notes
from app.services.run_export import (
    BundleTooLarge,
    _assay_rows,
    _BudgetedArchive,
    _BudgetedMember,
    _ChunkedBuffer,
    _curation_actions,
    _drain,
    _event_rows,
    _keyset_rows,
    _open_text,
    _phase_rows,
    _sample_rows,
    _write_csv,
    _write_json_array,
    _write_json_lines,
    _write_source,
    _write_timeseries,
    run_document,
)
from app.services.run_export_sources import resolve_sources
from app.services.scientific_catalog import (
    run_data_catalog_fingerprint,
    scientific_catalog_fingerprint,
)
from app.services.superseded_snapshots import iter_verified_superseded_snapshot_bytes
from app.services.workspace_export_catalog import build_workspace_meta
from app.services.workspace_export_experiments import build_experiment_record
from app.services.workspace_export_outputs import (
    build_experiment_effects_captures,
    build_workspace_boards,
    iter_workspace_artifacts,
    iter_workspace_reports,
    preflight_output_bytes,
)
from app.services.workspace_export_runs import (
    build_run_declarations,
    build_run_retained_results,
    run_superseded_snapshot_jobs,
)

logger = logging.getLogger(__name__)

WORKSPACE_BUNDLE_PREPARATION_SECONDS = 30


@dataclass(frozen=True)
class PreparedWorkspaceBundle:
    """Prepared temporary archive path and metadata ready for HTTP delivery."""

    path: Path
    filename: str
    counts: WorkspaceBundleCounts
    export_scope: WorkspaceExportScope = "full"


class _HashedBudgetedMember(_BudgetedMember):
    """Wrap a ZIP member stream to track SHA-256 and exact byte count while enforcing budget."""

    def __init__(
        self,
        member: IO[bytes],
        budget: _ChunkedBuffer,
        member_path: str,
        recorded: list[WorkspaceBundleMember],
    ) -> None:
        super().__init__(member, budget)
        self._member_path = member_path
        self._recorded = recorded
        self._digest = Sha256Stream()
        self._size = 0
        self._finished = False

    def write(self, data: Buffer) -> int:
        with memoryview(data) as view:
            self._digest.update(view)
            self._size += view.nbytes
        return super().write(data)

    def close(self) -> None:
        try:
            super().close()
        finally:
            if not self._finished:
                self._finished = True
                self._recorded.append(
                    WorkspaceBundleMember(
                        path=self._member_path,
                        sha256=self._digest.hexdigest(),
                        bytes=self._size,
                    )
                )


class _TrackedBudgetedArchive(_BudgetedArchive):
    """Budgeted ZIP archive that records SHA-256 and byte length of every non-manifest member."""

    def __init__(self, budget: _ChunkedBuffer) -> None:
        super().__init__(budget, "w", zipfile.ZIP_DEFLATED)
        self.members: list[WorkspaceBundleMember] = []

    def open(
        self,
        name: str | zipfile.ZipInfo,
        mode: Literal["r", "w"] = "r",
        pwd: bytes | None = None,
        *,
        force_zip64: bool = False,
    ) -> IO[bytes]:
        member = zipfile.ZipFile.open(self, name, mode, pwd, force_zip64=force_zip64)
        if mode != "w":
            return member
        member_name = name.filename if isinstance(name, zipfile.ZipInfo) else name
        if member_name == MANIFEST_MEMBER:
            return type_cast(IO[bytes], _BudgetedMember(member, self.budget))
        return type_cast(
            IO[bytes], _HashedBudgetedMember(member, self.budget, member_name, self.members)
        )


def workspace_bundle_filename(workspace: Workspace) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (workspace.slug or workspace.name).lower()).strip("-")
    prefix = (slug or "workspace")[:60]
    return f"{prefix}-{str(workspace.id)[:8]}-workspace.zip"


def _write_model_json(
    archive: _TrackedBudgetedArchive,
    buffer: _ChunkedBuffer,
    member: str,
    model: BaseModel,
    *,
    by_alias: bool = False,
    indent: int | None = 2,
) -> Iterator[bytes]:
    payload = model.model_dump_json(indent=indent, by_alias=by_alias).encode("utf-8")
    with archive.open(member, "w", force_zip64=True) as stream:
        stream.write(payload)
    yield from _drain(buffer)


def _write_dict_json(
    archive: _TrackedBudgetedArchive,
    buffer: _ChunkedBuffer,
    member: str,
    payload: dict[str, object],
) -> Iterator[bytes]:
    with _open_text(archive, member) as stream:
        json.dump(payload, stream, indent=2, sort_keys=True)
        stream.write("\n")
    yield from _drain(buffer)


def _workspace_audit_rows(
    db: Session,
    workspace_id: UUID,
    counter: list[int],
) -> Iterator[dict[str, object]]:
    query = db.query(AuditLog).filter(AuditLog.workspace_id == workspace_id)
    for log in _keyset_rows(query, AuditLog.event_time, AuditLog.id):
        counter[0] += 1
        payload = audit_log_export_payload(log)
        yield {field: payload[field] for field in AUDIT_EXPORT_FIELDS}


def _write_superseded_snapshot(
    archive: _TrackedBudgetedArchive,
    buffer: _ChunkedBuffer,
    member_path: str,
    *,
    storage_key: str,
    expected_sha256: str,
    expected_bytes: int | None,
    expected_workspace_id: UUID,
    expected_job_id: UUID,
) -> Iterator[bytes]:
    with archive.open(member_path, "w", force_zip64=True) as stream:
        for chunk in iter_verified_superseded_snapshot_bytes(
            storage_key,
            expected_sha256=expected_sha256,
            expected_bytes=expected_bytes,
            expected_workspace_id=expected_workspace_id,
            expected_job_id=expected_job_id,
        ):
            stream.write(chunk)
            yield from _drain(buffer)
    yield from _drain(buffer)


def prepare_workspace_bundle(
    db: Session,
    actor: Principal,
    *,
    include_superseded_snapshots: bool = False,
    include_audit: bool = True,
) -> PreparedWorkspaceBundle:
    """Write a bounded Workspace Bundle ZIP to a temp file inside the read snapshot."""
    if actor.delegated is not None and include_superseded_snapshots:
        raise Refusal(RefusalKind.FORBIDDEN, "workspace_permission_denied")
    effective_include_audit = include_audit and actor.delegated is None
    export_scope: WorkspaceExportScope = "full" if effective_include_audit else "scientific"
    workspace_ref = active_workspace(actor)
    workspace = db.get(Workspace, workspace_ref.id)
    if workspace is None:
        raise NotVisible()
    filename = workspace_bundle_filename(workspace)
    counts_out: list[WorkspaceBundleCounts] = []
    stored = tempfile.NamedTemporaryFile(prefix="fermplot-workspace-", suffix=".zip", delete=False)
    path = Path(stored.name)
    try:
        with stored:
            for chunk in iter_workspace_bundle(
                db,
                actor,
                workspace,
                counts_out=counts_out,
                include_superseded_snapshots=include_superseded_snapshots,
                include_audit=effective_include_audit,
            ):
                stored.write(chunk)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return PreparedWorkspaceBundle(
        path=path,
        filename=filename,
        counts=counts_out[0],
        export_scope=export_scope,
    )


def iter_workspace_bundle(
    db: Session,
    actor: Principal,
    workspace: Workspace,
    *,
    counts_out: list[WorkspaceBundleCounts] | None = None,
    include_superseded_snapshots: bool = False,
    include_audit: bool = True,
) -> Iterator[bytes]:
    """Stream Workspace Bundle ZIP chunks inside the caller's scientific read snapshot."""
    buffer = _ChunkedBuffer(
        max_bytes=WORKSPACE_BUNDLE_MAX_BYTES,
        preparation_seconds=WORKSPACE_BUNDLE_PREPARATION_SECONDS,
    )
    buffer.check()
    try:
        yield from _iter_workspace_members(
            db,
            actor,
            workspace,
            buffer,
            counts_out=counts_out,
            include_superseded_snapshots=include_superseded_snapshots,
            include_audit=include_audit and actor.delegated is None,
        )
    except Exception:
        logger.exception(
            "Workspace export bundle preparation failed",
            extra={"workspace_id": str(workspace.id), "actor": actor.display_name},
        )
        raise


def _iter_workspace_members(
    db: Session,
    actor: Principal,
    workspace: Workspace,
    buffer: _ChunkedBuffer,
    *,
    counts_out: list[WorkspaceBundleCounts] | None = None,
    include_superseded_snapshots: bool = False,
    include_audit: bool = True,
) -> Iterator[bytes]:
    # Every stored point, even a withheld value, writes one row. The separators and
    # CRLF alone can exceed the uncompressed budget before any arrays are fetched.
    points = db.scalar(
        select(func.sum(MeasurementChannel.point_count)).where(
            MeasurementChannel.workspace_id == workspace.id
        )
    )
    if (points or 0) * (len(TIMESERIES_HEADER) - 1 + 2) > buffer.max_bytes:
        raise BundleTooLarge()

    artifact_report_bytes, effects_bytes = preflight_output_bytes(db, workspace.id)
    if artifact_report_bytes + effects_bytes > buffer.max_bytes:
        raise BundleTooLarge()

    catalog_fp = scientific_catalog_fingerprint(db)
    run_catalog_fp = run_data_catalog_fingerprint(db)
    schemas = bundle_json_schemas()
    workspace_meta = build_workspace_meta(db, workspace)
    experiments = (
        db.query(Experiment)
        .filter(Experiment.workspace_id == workspace.id)
        .order_by(Experiment.created_at, Experiment.id)
        .all()
    )
    runs = (
        db.query(Run)
        .filter(Run.workspace_id == workspace.id)
        .order_by(Run.created_at, Run.id)
        .all()
    )

    included_sources: list[WorkspaceBundleIncludedSource] = []
    omitted_sources: list[WorkspaceBundleOmittedSource] = []
    source_count = 0
    sample_counter = [0]
    effects_capture_count = 0
    audit_counter = [0]

    with _TrackedBudgetedArchive(buffer) as archive:
        for schema_path, schema_doc in schemas.items():
            yield from _write_dict_json(archive, buffer, schema_path, schema_doc)

        yield from _write_model_json(archive, buffer, WORKSPACE_MEMBER, workspace_meta)

        for experiment in experiments:
            record = build_experiment_record(db, experiment)
            yield from _write_model_json(
                archive, buffer, f"experiments/{experiment.id}/experiment.json", record
            )
            effects_record = build_experiment_effects_captures(db, workspace.id, experiment.id)
            if effects_record is not None:
                effects_capture_count += len(effects_record.captures)
                yield from _write_model_json(
                    archive,
                    buffer,
                    f"experiments/{experiment.id}/effects_captures.json",
                    effects_record,
                    indent=None,
                )

        for run in runs:
            prefix = f"runs/{run.id}"
            detail = run_document(db, actor, run, catalog_fingerprint=run_catalog_fp)
            yield from _write_dict_json(archive, buffer, f"{prefix}/run.json", detail)
            yield from _write_json_array(
                archive, buffer, f"{prefix}/curation_actions.json", _curation_actions(db, run)
            )
            yield from _write_timeseries(
                archive, buffer, db, actor, run, member_prefix=f"{prefix}/"
            )
            yield from _write_csv(
                archive,
                buffer,
                f"{prefix}/samples.csv",
                SAMPLES_HEADER,
                _sample_rows(db, run, counter=sample_counter),
            )
            yield from _write_csv(
                archive, buffer, f"{prefix}/assays.csv", ASSAYS_HEADER, _assay_rows(db, run)
            )
            endpoints = endpoint_readings.csv_rows(db, run.id)
            if (first := next(endpoints, None)) is not None:
                yield from _write_csv(
                    archive,
                    buffer,
                    f"{prefix}/endpoints.csv",
                    ENDPOINTS_HEADER,
                    chain([first], endpoints),
                )
            yield from _write_csv(
                archive, buffer, f"{prefix}/events.csv", EVENTS_HEADER, _event_rows(db, run)
            )
            yield from _write_csv(
                archive, buffer, f"{prefix}/phases.csv", PHASES_HEADER, _phase_rows(db, run)
            )
            declarations = build_run_declarations(db, run)
            yield from _write_model_json(
                archive, buffer, f"{prefix}/declarations.json", declarations
            )
            retained = build_run_retained_results(
                db,
                run,
                include_superseded_snapshots=include_superseded_snapshots,
            )
            yield from _write_model_json(
                archive, buffer, f"{prefix}/retained_results.json", retained
            )
            if include_superseded_snapshots:
                for snap_job in run_superseded_snapshot_jobs(db, run):
                    if (
                        snap_job.superseded_snapshot_storage_key is None
                        or snap_job.superseded_snapshot_sha256 is None
                    ):
                        continue
                    yield from _write_superseded_snapshot(
                        archive,
                        buffer,
                        f"{prefix}/superseded/{snap_job.id}.jsonl.gz",
                        storage_key=snap_job.superseded_snapshot_storage_key,
                        expected_sha256=snap_job.superseded_snapshot_sha256,
                        expected_bytes=snap_job.superseded_snapshot_bytes,
                        expected_workspace_id=workspace.id,
                        expected_job_id=snap_job.id,
                    )
            sources = resolve_sources(db, run, member_prefix=f"{prefix}/sources/")
            for source in sources.included:
                yield from _write_source(archive, buffer, source)
                included_sources.append(
                    WorkspaceBundleIncludedSource(
                        run_id=run.id,
                        data_source_id=UUID(source.data_source_id),
                        member=source.member,
                        filename=source.filename,
                        source_type=source.source_type,
                        checksum_sha256=source.checksum,
                        integrity=(
                            "verified_sha256"
                            if source.checksum is not None
                            else "unverified_source"
                        ),
                        sheet=source.read_under.get("sheet"),
                        source_profile=source.read_under.get("source_profile"),
                    )
                )
                source_count += 1
            for omitted in sources.omitted:
                omitted_sources.append(
                    WorkspaceBundleOmittedSource(
                        run_id=run.id,
                        data_source_id=UUID(omitted["data_source_id"]),
                        filename=omitted["filename"],
                        source_type=omitted["source_type"],
                        reason=omitted["reason"],
                        sheet=omitted.get("sheet"),
                        source_profile=omitted.get("source_profile"),
                    )
                )

        if buffer.member_bytes + artifact_report_bytes > buffer.max_bytes:
            raise BundleTooLarge()

        artifact_count = 0
        for artifact in iter_workspace_artifacts(db, workspace.id):
            buffer.check()
            artifact_count += 1
            yield from _write_model_json(
                archive, buffer, f"artifacts/{artifact.id}/artifact.json", artifact, indent=None
            )

        boards = build_workspace_boards(db, workspace.id)
        for board in boards:
            buffer.check()
            yield from _write_model_json(archive, buffer, f"boards/{board.id}/board.json", board)

        report_count = 0
        for report in iter_workspace_reports(db, workspace.id):
            buffer.check()
            report_count += 1
            yield from _write_model_json(
                archive, buffer, f"reports/{report.id}/report.json", report, indent=None
            )

        if include_audit:
            notes = export_notes(db, workspace.id)
            if (first := next(notes, None)) is not None:
                yield from _write_json_lines(archive, buffer, "notes.jsonl", chain([first], notes))
            yield from _write_json_lines(
                archive,
                buffer,
                AUDIT_MEMBER,
                _workspace_audit_rows(db, workspace.id, audit_counter),
            )

        export_scope: WorkspaceExportScope = "full" if include_audit else "scientific"
        counts = WorkspaceBundleCounts(
            experiments=len(experiments),
            runs=len(runs),
            vessels=len(workspace_meta.vessels),
            samples=sample_counter[0],
            sources=source_count,
            omitted_sources=len(omitted_sources),
            audit_events=audit_counter[0],
            reports=report_count,
            artifacts=artifact_count,
            boards=len(boards),
            effects_captures=effects_capture_count,
        )
        manifest = WorkspaceBundleManifest(
            bundle_format_version=WORKSPACE_BUNDLE_FORMAT_VERSION,
            run_bundle_format_version=RUN_BUNDLE_FORMAT_VERSION,
            export_scope=export_scope,
            generated_at=utc_now(),
            catalog_fingerprint=catalog_fp,
            workspace=WorkspaceBundleWorkspaceRef(id=workspace.id, name=workspace.name),
            counts=counts,
            schemas=list(schemas),
            members=archive.members,
            included_sources=included_sources,
            omitted_sources=omitted_sources,
        )
        yield from _write_model_json(archive, buffer, MANIFEST_MEMBER, manifest)

    if counts_out is not None:
        counts_out.append(counts)
    yield buffer.take()
