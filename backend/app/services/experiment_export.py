"""Coherent bounded study selections and formula-safe typed planning CSV."""

import io
import json
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.authorization import workspace_not_found
from app.models.domain import (
    ConditionAssignment,
    Experiment,
    ExperimentCompletionSnapshot,
    ExperimentDesignUnit,
    FactorDefinition,
    FactorDefinitionVersion,
    Run,
    Unit,
)
from app.schemas.experiment_export import (
    ExperimentExportManifest,
    ExperimentExportSelection,
    ExperimentExportSource,
)
from app.services.csv_safety import SafeCsvWriter
from app.services.experiment_context import (
    CONTEXT_BYTES,
    MANIFEST_BYTES,
    _field_value,
    _pages,
    encoded_context,
)
from app.services.experiments import visible_experiment
from app.services.scientific_catalog import read_catalog_epoch


def _rows(db, statement):
    result = []
    size = 0
    for page in _pages(db, statement):
        for row in page:
            value = {key: _field_value(key, item) for key, item in row.items()}
            size += len(json.dumps(value).encode()) + 2
            if size > CONTEXT_BYTES:
                raise HTTPException(413, detail={"code": "context_snapshot_too_large"})
            result.append(value)
    return result


def _selection(units, total, requested, limit, offset, include_retired):
    return ExperimentExportSelection(
        mode="explicit" if requested is not None else "page",
        unit_ids=[row["id"] for row in units],
        total_units=total,
        selected_units=len(units),
        limit=len(requested) if requested is not None else limit,
        offset=0 if requested is not None else offset,
        has_more=False if requested is not None else offset + len(units) < total,
        include_retired=include_retired,
    )


def _current_context(db, experiment, units):
    unit_ids = [row["id"] for row in units]
    scope = {"experiment_id": experiment.id, "workspace_id": experiment.workspace_id}
    context = {
        "schema_version": 1,
        "catalogue_epoch": str(read_catalog_epoch(db)),
        "experiment": {
            column.name: _field_value(
                column.name,
                getattr(
                    experiment, "experiment_metadata" if column.name == "metadata" else column.name
                ),
            )
            for column in Experiment.__table__.columns
        },
        "design_units": units,
    }
    context["conditions"] = _rows(
        db,
        select(ConditionAssignment.__table__)
        .filter_by(**scope)
        .where(
            ConditionAssignment.unit_id.in_(unit_ids),
            ConditionAssignment.superseded_at.is_(None),
        )
        .order_by(
            ConditionAssignment.unit_id,
            ConditionAssignment.factor_id,
            ConditionAssignment.kind,
            ConditionAssignment.id,
        ),
    )
    pinned_factors = {row["factor_id"] for row in context["conditions"]}
    context["factors"] = _rows(
        db,
        select(FactorDefinition.__table__)
        .filter_by(**scope)
        .where(
            or_(
                FactorDefinition.retired_at.is_(None),
                FactorDefinition.id.in_(pinned_factors),
            )
        )
        .order_by(FactorDefinition.position, FactorDefinition.id),
    )
    latest = (
        select(FactorDefinitionVersion.id)
        .where(
            FactorDefinitionVersion.factor_id.in_(
                [row["id"] for row in context["factors"] if row["retired_at"] is None]
            )
        )
        .distinct(FactorDefinitionVersion.factor_id)
        .order_by(FactorDefinitionVersion.factor_id, FactorDefinitionVersion.version.desc())
    )
    context["factor_versions"] = _rows(
        db,
        select(FactorDefinitionVersion.__table__)
        .where(
            or_(
                FactorDefinitionVersion.id.in_(latest),
                FactorDefinitionVersion.id.in_(
                    [row["factor_version_id"] for row in context["conditions"]]
                ),
            )
        )
        .order_by(FactorDefinitionVersion.factor_id, FactorDefinitionVersion.version),
    )
    run_ids = [row["current_run_id"] for row in units if row["current_run_id"] is not None]
    context["runs"] = _rows(
        db,
        select(
            Run.id,
            Run.experiment_id,
            Run.name,
            Run.status,
            Run.data_revision,
        )
        .where(Run.workspace_id == experiment.workspace_id, Run.id.in_(run_ids))
        .order_by(Run.id),
    )
    remaining = {row["unit_id"] for row in context["factor_versions"] if row["unit_id"] is not None}
    catalogue_units, seen = [], set()
    context["catalogue_units"] = catalogue_units
    byte_count = len(encoded_context(context))
    while remaining:
        selected = sorted(remaining - seen)
        if not selected:
            break
        seen.update(selected)
        for start in range(0, len(selected), 200):
            page = _rows(
                db,
                select(Unit.__table__)
                .where(Unit.id.in_(selected[start : start + 200]))
                .order_by(Unit.id),
            )
            for row in page:
                byte_count += len(json.dumps(row).encode()) + 2
                if byte_count > CONTEXT_BYTES:
                    raise HTTPException(413, detail={"code": "context_snapshot_too_large"})
                catalogue_units.append(row)
        remaining = {
            row["base_unit_id"] for row in catalogue_units if row["base_unit_id"] is not None
        } - seen
    context["catalogue_units"] = sorted(catalogue_units, key=lambda row: row["id"])
    encoded_context(context)
    return context


def _historical_context(snapshot, requested, limit, offset, include_retired):
    frozen = snapshot.context_snapshot
    all_units = sorted(frozen["design_units"], key=lambda row: (row["position"], row["id"]))
    if requested is not None and not set(requested) <= {row["id"] for row in all_units}:
        raise workspace_not_found("Design unit not found")
    eligible = [row for row in all_units if include_retired or row["retired_at"] is None]
    if requested is None:
        units = eligible[offset : offset + limit]
    else:
        units = [row for row in eligible if row["id"] in requested]
        if len(units) != len(requested):
            raise HTTPException(409, detail={"code": "unit_retired"})
    selected_ids = {row["id"] for row in units}
    conditions = [row for row in frozen["conditions"] if row["unit_id"] in selected_ids]
    factor_ids = {row["factor_id"] for row in conditions} | {
        row["id"] for row in frozen["factors"] if row["retired_at"] is None
    }
    versions = [row for row in frozen["factor_versions"] if row["factor_id"] in factor_ids]
    current_runs = {row["current_run_id"] for row in units if row["current_run_id"] is not None}
    context = {
        "schema_version": frozen["schema_version"],
        "catalogue_epoch": frozen["catalogue_epoch"],
        "experiment": frozen["experiment"],
        "design_units": units,
        "conditions": conditions,
        "factors": sorted(
            [row for row in frozen["factors"] if row["id"] in factor_ids],
            key=lambda row: (row["position"], row["id"]),
        ),
        "factor_versions": versions,
        "catalogue_units": frozen["catalogue_units"],
        "runs": [row for row in frozen["runs"] if row["id"] in current_runs],
    }
    return context, _selection(units, len(eligible), requested, limit, offset, include_retired)


def export_experiment(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    *,
    unit_ids: list[UUID] | None,
    limit: int,
    offset: int,
    include_retired: bool,
    completion_snapshot_id: UUID | None,
) -> ExperimentExportManifest:
    """Read one explicitly identified selection inside the scientific read snapshot."""
    experiment = visible_experiment(db, workspace_id, experiment_id)
    requested = [str(value) for value in unit_ids] if unit_ids is not None else None
    if requested is not None and (len(requested) != len(set(requested)) or offset != 0):
        raise HTTPException(422, detail={"code": "invalid_export_selection"})
    if completion_snapshot_id is not None:
        snapshot = (
            db.query(ExperimentCompletionSnapshot)
            .filter(
                ExperimentCompletionSnapshot.workspace_id == workspace_id,
                ExperimentCompletionSnapshot.experiment_id == experiment_id,
                ExperimentCompletionSnapshot.id == completion_snapshot_id,
            )
            .first()
        )
        if snapshot is None:
            raise workspace_not_found("Completion snapshot not found")
        context, selection = _historical_context(
            snapshot, requested, limit, offset, include_retired
        )
        result = ExperimentExportManifest(
            source=ExperimentExportSource(
                kind="completion_snapshot",
                experiment_id=experiment_id,
                record_revision=str(snapshot.record_revision),
                context_revision=str(snapshot.context_revision),
                completion_snapshot_id=snapshot.id,
            ),
            selection=selection,
            context=context,
            response_manifest=snapshot.response_manifest,
            completion={
                "id": str(snapshot.id),
                "conclusion": snapshot.conclusion,
                "digest": snapshot.digest,
                "created_at": snapshot.created_at.isoformat(),
                "change_id": str(snapshot.change_id),
                "receipt_id": str(snapshot.receipt_id),
            },
        )
    else:
        query = db.query(ExperimentDesignUnit).filter(
            ExperimentDesignUnit.workspace_id == workspace_id,
            ExperimentDesignUnit.experiment_id == experiment_id,
        )
        if requested is not None and query.filter(
            ExperimentDesignUnit.id.in_(requested)
        ).count() != len(requested):
            raise workspace_not_found("Design unit not found")
        if not include_retired:
            query = query.filter(ExperimentDesignUnit.retired_at.is_(None))
        total = query.count()
        selected_query = query.order_by(ExperimentDesignUnit.position, ExperimentDesignUnit.id)
        if requested is not None:
            selected_query = selected_query.filter(ExperimentDesignUnit.id.in_(requested)).limit(
                200
            )
        else:
            selected_query = selected_query.offset(offset).limit(limit)
        units = [
            {
                column.name: _field_value(column.name, getattr(row, column.name))
                for column in ExperimentDesignUnit.__table__.columns
            }
            for row in selected_query.all()
        ]
        if requested is not None and len(units) != len(requested):
            raise HTTPException(409, detail={"code": "unit_retired"})
        result = ExperimentExportManifest(
            source=ExperimentExportSource(
                kind="current",
                experiment_id=experiment_id,
                record_revision=str(experiment.record_revision),
                context_revision=str(experiment.context_revision),
            ),
            selection=_selection(units, total, requested, limit, offset, include_retired),
            context=_current_context(db, experiment, units),
            response_manifest={
                "schema_version": 1,
                "availability": "responses_unavailable",
                "responses": [],
            },
        )
    encoded_context(result.model_dump(mode="json"), maximum=MANIFEST_BYTES)
    return result


def design_csv(manifest: ExperimentExportManifest) -> bytes:
    """Serialize typed planned/recorded values with their exact pinned definition names."""
    stream = io.StringIO(newline="")
    writer = SafeCsvWriter(stream)
    context, selection, source = manifest.context, manifest.selection, manifest.source
    headers = [
        "row_kind",
        "selection_mode",
        "total_units",
        "selected_units",
        "limit",
        "offset",
        "has_more",
        "source_kind",
        "experiment_id",
        "experiment_name",
        "record_revision",
        "context_revision",
        "completion_snapshot_id",
        "response_availability",
        "unit_id",
        "unit_position",
        "unit_label",
        "sample_role",
        "design_role",
        "block_label",
        "replicate_group",
        "replicate_kind",
        "placement",
        "run_id",
        "run_data_revision",
        "condition_kind",
        "factor_id",
        "factor_version_id",
        "factor_name",
        "value_numeric",
        "value_categorical",
        "value_unit_id",
        "value_unit_symbol",
        "dimensionless",
        "provenance",
        "reason",
    ]
    writer.writerow(headers)
    base = {
        "selection_mode": selection.mode,
        "total_units": selection.total_units,
        "selected_units": selection.selected_units,
        "limit": selection.limit,
        "offset": selection.offset,
        "has_more": selection.has_more,
        "source_kind": source.kind,
        "experiment_id": source.experiment_id,
        "experiment_name": context["experiment"]["name"],
        "record_revision": source.record_revision,
        "context_revision": source.context_revision,
        "completion_snapshot_id": source.completion_snapshot_id,
        "response_availability": manifest.response_manifest["availability"],
    }
    versions = {row["id"]: row for row in context["factor_versions"]}
    units = {row["id"]: row for row in context["catalogue_units"]}
    runs = {row["id"]: row for row in context["runs"]}
    assignments = {}
    for row in context["conditions"]:
        assignments.setdefault(row["unit_id"], []).append(row)
    rows_written = 0
    for unit in context["design_units"]:
        fields = {
            **base,
            "unit_id": unit["id"],
            "unit_position": unit["position"],
            "unit_label": unit["label"],
            "run_id": unit["current_run_id"],
            "run_data_revision": runs.get(unit["current_run_id"], {}).get("data_revision"),
        }
        fields.update(
            {
                key: unit[key]
                for key in (
                    "sample_role",
                    "design_role",
                    "block_label",
                    "replicate_group",
                    "replicate_kind",
                    "placement",
                )
            }
        )
        conditions = sorted(
            assignments.get(unit["id"], []),
            key=lambda row: (row["factor_id"], row["kind"], row["id"]),
        )
        for condition in conditions or [None]:
            row = {**fields, "row_kind": "condition" if condition else "unit"}
            if condition:
                version = versions[condition["factor_version_id"]]
                row.update(
                    {
                        key: condition[key]
                        for key in (
                            "factor_id",
                            "factor_version_id",
                            "value_numeric",
                            "value_categorical",
                            "provenance",
                            "reason",
                        )
                    }
                )
                row.update(
                    {
                        "condition_kind": condition["kind"],
                        "factor_name": version["name"],
                        "value_unit_id": version["unit_id"],
                        "dimensionless": version["dimensionless"],
                        "value_unit_symbol": units.get(version["unit_id"], {}).get("symbol"),
                    }
                )
            writer.writerow([row.get(key) for key in headers])
            rows_written += 1
            if stream.tell() > MANIFEST_BYTES:
                raise HTTPException(413, detail={"code": "export_too_large"})
    if not rows_written:
        writer.writerow([{**base, "row_kind": "selection"}.get(key) for key in headers])
    encoded = stream.getvalue().encode("utf-8")
    if len(encoded) > MANIFEST_BYTES:
        raise HTTPException(413, detail={"code": "export_too_large"})
    return encoded
