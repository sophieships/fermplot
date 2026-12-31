"""Reconcile physical sample facts when a reporting file leaves or returns."""

from collections import defaultdict
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, undefer

from app.core.withdrawal_kinds import WITHDRAWAL_KIND_DEFAULT, WITHDRAWAL_KIND_ORIGIN
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import DataSource, Run, RunOriginKind, Sample, SampleImport
from app.services.assay_sample_metadata import ResolvedSampleMetadata
from app.services.assay_samples import (
    AssaySampleRefused,
    reconcile_assay_sample,
    sample_metadata_snapshot,
)


def reconcile_imports(db: Session, source: DataSource, *, returning: bool) -> dict[UUID, set[str]]:
    """Rebuild only the fields owned by the changing file. Never overwrite a correction."""
    ids = select(SampleImport.sample_id).where(SampleImport.data_source_id == source.id)
    links: dict[UUID, dict[UUID, dict[str, Any]]] = defaultdict(dict)
    for link in db.scalars(
        select(SampleImport)
        .where(SampleImport.sample_id.in_(ids))
        .execution_options(populate_existing=True)
    ):
        if link.reported is None:
            raise Refusal(
                RefusalKind.CONFLICT,
                "sample_provenance_missing",
                message="Reprocess the earlier assay files to identify which fields each supplied.",
            )
        links[link.sample_id][link.data_source_id] = link.reported
    changes: dict[UUID, set[str]] = {}
    if not links:
        return changes
    run = db.get_one(Run, source.run_id)
    samples = db.scalars(
        select(Sample)
        .options(undefer(Sample.correction_history))
        .where(Sample.id.in_(ids))
        .execution_options(populate_existing=True)
        .with_for_update()
    )
    for sample in samples:
        imports = links[sample.id]
        facts = imports.pop(source.id)
        if returning:
            fields = dict(facts)
            fields.pop("manual", None)
            if fields["sample_ts_utc"] is not None:
                fields["sample_ts_utc"] = datetime.fromisoformat(fields["sample_ts_utc"])
            try:
                reconcile_assay_sample(
                    db,
                    sample,
                    ResolvedSampleMetadata(**fields),
                    0,
                    str(source.id),
                    run.origin_ts_utc,
                    origin_declared=run.origin_kind == RunOriginKind.DECLARED,
                )
            except AssaySampleRefused as exc:
                raise Refusal(RefusalKind.CONFLICT, exc.code, message=str(exc)) from exc
            continue
        keep = set(facts.get("manual", []))
        keep.update(k for correction in sample.correction_history for k in correction["after"])
        others = imports.values()
        keep.update(k for other in others for k, v in other.items() if v is not None)
        before = sample_metadata_snapshot(sample)
        for key in before:
            if key in keep or key in ("kind_origin", "timezone", "sample_ts_raw"):
                continue
            if key == "withdrawal_kind":
                if facts.get(key) is not None:
                    sample.withdrawal_kind = WITHDRAWAL_KIND_DEFAULT
                    sample.kind_origin = WITHDRAWAL_KIND_ORIGIN.copy()
            elif key == "sample_time_hours":
                sample.sample_time_hours = None
            elif facts.get(key) is not None:
                setattr(sample, key, None)
        if sample.sample_ts_utc is None:
            sample.sample_ts_raw = sample.timezone = None
            if "sample_time_hours" not in facts.get("manual", []) and not any(
                "sample_time_hours" in entry["after"] for entry in sample.correction_history
            ):
                sample.sample_time_hours = next(
                    (
                        row["sample_time_hours"]
                        for row in others
                        if row["sample_time_hours"] is not None
                    ),
                    None,
                )
        cleared = {
            key
            for key, value in before.items()
            if key not in ("kind_origin", "timezone", "sample_ts_raw")
            and value != getattr(sample, key)
            and not (
                key == "sample_time_hours"
                and sample.sample_ts_utc is not None
                and run.origin_ts_utc is not None
            )
        }
        if cleared:
            changes[sample.id] = cleared
    db.flush()
    return changes
