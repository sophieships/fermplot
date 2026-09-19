"""Coherent bounded study selections and formula-safe typed planning CSV."""

import io
import json
from collections import Counter
from uuid import UUID

from fastapi import HTTPException
from pydantic import TypeAdapter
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
    ExperimentMatrixExport,
    MatrixCompletionSource,
)
from app.schemas.experiment_lifecycle import (
    CompletionResponseManifest,
    CompletionUnavailableManifest,
)
from app.schemas.prepared_study import PreparedGroupCount, PreparedSelection, PreparedStudy
from app.services.csv_safety import SafeCsvWriter
from app.services.experiment_context import (
    CONTEXT_BYTES,
    MANIFEST_BYTES,
    _field_value,
    _pages,
    encoded_context,
)
from app.services.experiments import visible_experiment
from app.services.prepared_study import page_matrix, project_matrix, read_study_matrix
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


def export_response_matrix(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    selection: PreparedSelection,
    completion_snapshot_id: UUID | None,
) -> ExperimentMatrixExport:
    """Export current prepared data or an immutable milestone's selected scalar evidence."""
    completion = None
    if completion_snapshot_id is None:
        matrix = read_study_matrix(db, workspace_id, experiment_id, selection)
    else:
        visible_experiment(db, workspace_id, experiment_id)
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
        frozen = TypeAdapter(CompletionResponseManifest).validate_json(
            json.dumps(snapshot.response_manifest)
        )
        if isinstance(frozen, CompletionUnavailableManifest):
            raise HTTPException(409, detail={"code": "completion_responses_unavailable"})
        matrix = select_frozen_matrix(frozen.matrix, selection)
        completion = MatrixCompletionSource(
            id=snapshot.id, conclusion=snapshot.conclusion, digest=snapshot.digest,
            created_at=snapshot.created_at, change_id=snapshot.change_id,
            receipt_id=snapshot.receipt_id,
            acknowledge_incomplete=frozen.acknowledge_incomplete,
            incomplete_reasons=frozen.incomplete_reasons,
        )
    manifest = ExperimentMatrixExport(
        source=ExperimentExportSource(
            kind="completion_snapshot" if completion is not None else "current",
            experiment_id=matrix.experiment_id,
            record_revision=matrix.record_revision, context_revision=matrix.context_revision,
            completion_snapshot_id=completion_snapshot_id,
        ),
        matrix=matrix,
        completion=completion,
    )
    encoded_context(manifest.model_dump(mode="json"), maximum=MANIFEST_BYTES)
    return manifest


def select_frozen_matrix(matrix: PreparedStudy, selection: PreparedSelection) -> PreparedStudy:
    """Select and page frozen evidence without consulting current study or catalogue rows."""
    definitions = {response.id: response for response in matrix.responses}
    response_ids = (
        selection.response_ids if selection.response_ids is not None
        else [response.id for response in matrix.responses[:4]]
    )
    if not set(response_ids) <= definitions.keys():
        raise workspace_not_found("Response not found")
    if selection.sort_response_id is not None and selection.sort_response_id not in response_ids:
        raise HTTPException(422, detail={"code": "matrix_sort_response_not_selected"})
    references = {run.id for run in matrix.rows if run.membership == "reference"}
    if not set(selection.reference_run_ids) <= references:
        raise workspace_not_found("Reference not found")
    cohort = {
        run.id: run for run in matrix.rows
        if run.membership == "home" or run.id in selection.reference_run_ids
    }
    if selection.run_ids is not None:
        if not set(selection.run_ids) <= cohort.keys():
            raise workspace_not_found("Run not found")
        cohort = {identity: cohort[identity] for identity in selection.run_ids}
    selected = []
    for run in cohort.values():
        cells = {cell.response_id: cell for cell in run.cells}
        selected.append(run.model_copy(update={
            "cells": [cells[identity] for identity in response_ids],
        }))
    counts = Counter(
        (run.membership, run.archived, run.unit.sample_role if run.unit else None,
         run.unit.block_label if run.unit else None)
        for run in selected
    )
    groups = [
        PreparedGroupCount(
            membership=key[0], archived=key[1], sample_role=key[2], block_label=key[3], count=count,
        )
        for key, count in sorted(counts.items(), key=lambda item: (
            item[0][0], item[0][1], item[0][2] is None, item[0][2] or "",
            item[0][3] is None, item[0][3] or "",
        ))
    ]
    home = sum(group.count for group in groups if group.membership == "home")
    responses = [definitions[identity] for identity in response_ids]
    spec_ids = {response.spec_version_id for response in responses} | {
        cell.spec_version_id for run in selected for cell in run.cells if cell.spec_version_id
    }
    original = matrix.model_copy(update={
        "selection": selection,
        "resolved_run_ids": [run.id for run in selected],
        "rows": selected,
        "factor_columns": [], "filtered_runs": None, "treatment_groups": [],
        "responses": responses,
        "specs": [spec for spec in matrix.specs if spec.id in spec_ids],
        "totals": matrix.totals.model_copy(update={
            "home_runs": home, "references": len(selected) - home,
            "runs": len(selected), "groups": groups,
        }),
    })

    return page_matrix(project_matrix(original))


def matrix_csv(manifest: ExperimentMatrixExport) -> bytes:
    """Serialize the selected prepared cells with frozen context and consumed evidence."""
    stream = io.StringIO(newline="")
    writer = SafeCsvWriter(stream)
    matrix, source = manifest.matrix, manifest.source
    headers = [
        "row_kind", "source_kind", "experiment_id", "experiment_name",
        "record_revision", "context_revision", "completion_snapshot_id",
        "completion_digest", "catalogue_epoch", "active_plan_id", "active_plan_digest",
        "selection", "resolved_run_ids", "cohort_complete", "over_capacity", "totals",
        "response_definitions", "specifications",
        "run_id", "run_name", "run_data_revision", "archived", "membership",
        "reference_label", "reference_removed_at", "unit_id", "unit_label",
        "sample_role", "design_role", "block_label", "replicate_group",
        "replicate_kind", "placement", "conditions",
        "response_id", "response_label", "response_position", "objective",
        "target_value", "range_low", "range_high", "is_primary",
        "active_spec_version_id", "active_spec_digest",
        "consumed_spec_version_id", "consumed_spec_digest",
        "method", "implementation_digest", "analysis_run_id", "analysis_result_id",
        "input_manifest_id", "consumed_run_data_revision", "consumed_catalogue_epoch",
        "consumed_plan_registration_id", "consumed_plan_digest", "freshness",
        "freshness_reasons", "unavailable_reason", "outcome", "value", "reason",
        "scalar_accounting", "metric_id", "metric_name", "output", "output_unit",
        "acquisition", "window", "selected_count", "resolver_exclusions", "latest_job",
    ]
    projection_fields = [field for field in ("factor_columns", "filtered_runs", "treatment_groups")
                         if field in matrix.model_fields_set]
    headers.extend(projection_fields)
    writer.writerow(headers)
    base = {
        "source_kind": source.kind,
        "experiment_id": matrix.experiment_id,
        "experiment_name": matrix.experiment_name,
        "record_revision": source.record_revision,
        "context_revision": source.context_revision,
        "completion_snapshot_id": source.completion_snapshot_id,
        "completion_digest": manifest.completion.digest if manifest.completion else None,
    }
    selection_row = {
        **base,
        "row_kind": "selection",
        "response_definitions": [item.model_dump(mode="json") for item in matrix.responses],
        "specifications": [item.model_dump(mode="json") for item in matrix.specs],
        **matrix.model_dump(
            mode="json",
            include={
                "catalogue_epoch", "active_plan_id", "active_plan_digest", "selection",
                "resolved_run_ids", "cohort_complete", "over_capacity", "totals",
                *projection_fields,
            },
        ),
    }
    writer.writerow([selection_row.get(key) for key in headers])
    specs = {spec.id: spec for spec in matrix.specs}
    definitions = {definition.id: definition for definition in matrix.responses}
    for run in matrix.rows:
        run_fields = {
            **base,
            "run_id": run.id,
            "run_name": run.name,
            "run_data_revision": run.data_revision,
            "archived": run.archived,
            "membership": run.membership,
            "reference_label": run.reference_label,
            "reference_removed_at": run.reference_removed_at,
        }
        if run.unit is not None:
            unit = run.unit.model_dump(mode="json")
            run_fields.update({"unit_id": unit.pop("id"), "unit_label": unit.pop("label")})
            run_fields.update(unit)
        for cell in run.cells or [None]:
            row = {**run_fields, "row_kind": "cell" if cell else "run"}
            if cell is not None:
                definition = definitions[cell.response_id]
                active_spec = specs[definition.spec_version_id]
                consumed_spec = specs[cell.spec_version_id] if cell.spec_version_id else None
                row.update({
                    "response_id": definition.id,
                    "response_label": definition.label,
                    "response_position": definition.position,
                    "objective": definition.objective,
                    "target_value": definition.target_value,
                    "range_low": definition.range_low,
                    "range_high": definition.range_high,
                    "is_primary": definition.is_primary,
                    "active_spec_version_id": active_spec.id,
                    "active_spec_digest": active_spec.spec_digest,
                    "consumed_spec_version_id": cell.spec_version_id,
                    "consumed_spec_digest": consumed_spec.spec_digest if consumed_spec else None,
                    "consumed_run_data_revision": cell.run_data_revision,
                    "consumed_catalogue_epoch": cell.catalogue_epoch,
                    "consumed_plan_registration_id": cell.plan_registration_id,
                    "consumed_plan_digest": cell.plan_digest,
                })
                payload = cell.model_dump(mode="json")
                row.update({key: payload[key] for key in (
                    "method", "implementation_digest", "analysis_run_id", "analysis_result_id",
                    "input_manifest_id", "freshness", "freshness_reasons", "unavailable_reason",
                    "latest_job",
                )})
                if cell.scalar is not None:
                    scalar = cell.scalar.model_dump(mode="json")
                    row.update({key: scalar.pop(key) for key in ("outcome", "value", "reason")})
                    row["scalar_accounting"] = scalar
                if cell.evidence is not None:
                    row.update(cell.evidence.model_dump(mode="json"))
            writer.writerow([row.get(key) for key in headers])
            if stream.tell() > MANIFEST_BYTES:
                raise HTTPException(413, detail={"code": "export_too_large"})
    encoded = stream.getvalue().encode("utf-8")
    if len(encoded) > MANIFEST_BYTES:
        raise HTTPException(413, detail={"code": "export_too_large"})
    return encoded
