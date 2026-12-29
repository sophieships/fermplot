"""Experiment document builder for Workspace Bundle v1 exports."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy.orm import Session, selectinload

from app.models.analysis_plans import ExperimentAnalysisPlanRevision
from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    ConditionAssignment,
    Experiment,
    ExperimentCompletionSnapshot,
    ExperimentDesignUnit,
    ExperimentReferenceRun,
    ExperimentResponseDefinition,
    ExperimentResponseResult,
    ExperimentResponseSpecVersion,
    ExperimentUnitBinding,
    FactorDefinition,
    FactorDefinitionVersion,
)
from app.portable.fermplot.workspace_bundle_models import ExperimentBundleRecord


def _decimal_text(value: Decimal | None) -> str | None:
    return None if value is None else format(value, "f")


def build_experiment_record(db: Session, experiment: Experiment) -> ExperimentBundleRecord:
    """Build ``experiments/<experiment_id>/experiment.json``."""
    exp_id = experiment.id
    ws_id = experiment.workspace_id

    factors = (
        db.query(FactorDefinition)
        .filter(FactorDefinition.workspace_id == ws_id, FactorDefinition.experiment_id == exp_id)
        .order_by(FactorDefinition.position, FactorDefinition.id)
        .all()
    )
    factor_versions = (
        db.query(FactorDefinitionVersion)
        .filter(
            FactorDefinitionVersion.workspace_id == ws_id,
            FactorDefinitionVersion.experiment_id == exp_id,
        )
        .order_by(
            FactorDefinitionVersion.factor_id,
            FactorDefinitionVersion.version,
            FactorDefinitionVersion.id,
        )
        .all()
    )
    design_units = (
        db.query(ExperimentDesignUnit)
        .filter(
            ExperimentDesignUnit.workspace_id == ws_id,
            ExperimentDesignUnit.experiment_id == exp_id,
        )
        .order_by(ExperimentDesignUnit.position, ExperimentDesignUnit.id)
        .all()
    )
    unit_bindings = (
        db.query(ExperimentUnitBinding)
        .filter(
            ExperimentUnitBinding.workspace_id == ws_id,
            ExperimentUnitBinding.experiment_id == exp_id,
        )
        .order_by(ExperimentUnitBinding.created_at, ExperimentUnitBinding.id)
        .all()
    )
    conditions = (
        db.query(ConditionAssignment)
        .filter(
            ConditionAssignment.workspace_id == ws_id,
            ConditionAssignment.experiment_id == exp_id,
        )
        .order_by(ConditionAssignment.created_at, ConditionAssignment.id)
        .all()
    )
    reference_runs = (
        db.query(ExperimentReferenceRun)
        .filter(
            ExperimentReferenceRun.workspace_id == ws_id,
            ExperimentReferenceRun.experiment_id == exp_id,
        )
        .order_by(ExperimentReferenceRun.position, ExperimentReferenceRun.id)
        .all()
    )
    plans = (
        db.query(ExperimentAnalysisPlanRevision)
        .options(
            selectinload(ExperimentAnalysisPlanRevision.factor_codings),
            selectinload(ExperimentAnalysisPlanRevision.interaction),
            selectinload(ExperimentAnalysisPlanRevision.equivalence_targets),
            selectinload(ExperimentAnalysisPlanRevision.response_limits),
        )
        .filter(
            ExperimentAnalysisPlanRevision.workspace_id == ws_id,
            ExperimentAnalysisPlanRevision.experiment_id == exp_id,
        )
        .order_by(ExperimentAnalysisPlanRevision.revision, ExperimentAnalysisPlanRevision.id)
        .all()
    )
    snapshots = (
        db.query(ExperimentCompletionSnapshot)
        .filter(
            ExperimentCompletionSnapshot.workspace_id == ws_id,
            ExperimentCompletionSnapshot.experiment_id == exp_id,
        )
        .order_by(
            ExperimentCompletionSnapshot.record_revision,
            ExperimentCompletionSnapshot.id,
        )
        .all()
    )
    response_defs = (
        db.query(ExperimentResponseDefinition)
        .filter(
            ExperimentResponseDefinition.workspace_id == ws_id,
            ExperimentResponseDefinition.experiment_id == exp_id,
        )
        .order_by(ExperimentResponseDefinition.position, ExperimentResponseDefinition.id)
        .all()
    )
    spec_versions = (
        db.query(ExperimentResponseSpecVersion)
        .filter(
            ExperimentResponseSpecVersion.workspace_id == ws_id,
            ExperimentResponseSpecVersion.experiment_id == exp_id,
        )
        .order_by(
            ExperimentResponseSpecVersion.response_id,
            ExperimentResponseSpecVersion.version,
            ExperimentResponseSpecVersion.id,
        )
        .all()
    )
    response_results = (
        db.query(ExperimentResponseResult, AnalysisResult, AnalysisRun)
        .join(AnalysisResult, AnalysisResult.id == ExperimentResponseResult.analysis_result_id)
        .join(AnalysisRun, AnalysisRun.id == ExperimentResponseResult.analysis_run_id)
        .filter(
            ExperimentResponseResult.workspace_id == ws_id,
            ExperimentResponseResult.experiment_id == exp_id,
        )
        .order_by(
            ExperimentResponseResult.response_id,
            ExperimentResponseResult.run_id,
            ExperimentResponseResult.id,
        )
        .all()
    )

    return ExperimentBundleRecord(
        id=experiment.id,
        workspace_id=experiment.workspace_id,
        name=experiment.name,
        description=experiment.description,
        objective=experiment.objective,
        status=experiment.status,
        experiment_type=experiment.experiment_type,
        program=experiment.program,
        predecessor_id=experiment.predecessor_id,
        record_revision=experiment.record_revision,
        context_revision=experiment.context_revision,
        started_at=experiment.started_at,
        completed_at=experiment.completed_at,
        archived_at=experiment.archived_at,
        archived_from_status=experiment.archived_from_status,
        metadata=experiment.experiment_metadata,
        created_at=experiment.created_at,
        updated_at=experiment.updated_at,
        factors=[
            {
                "id": str(f.id),
                "name": f.name,
                "position": f.position,
                "kind": f.kind,
                "retired_at": f.retired_at.isoformat() if f.retired_at is not None else None,
                "created_at": f.created_at.isoformat(),
                "updated_at": f.updated_at.isoformat(),
            }
            for f in factors
        ],
        factor_versions=[
            {
                "id": str(v.id),
                "factor_id": str(v.factor_id),
                "version": v.version,
                "name": v.name,
                "kind": v.kind,
                "unit_id": str(v.unit_id) if v.unit_id is not None else None,
                "dimensionless": v.dimensionless,
                "levels": v.levels,
                "created_at": v.created_at.isoformat(),
            }
            for v in factor_versions
        ],
        design_units=[
            {
                "id": str(u.id),
                "current_run_id": str(u.current_run_id) if u.current_run_id is not None else None,
                "label": u.label,
                "position": u.position,
                "sample_role": u.sample_role,
                "design_role": u.design_role,
                "replicate_kind": u.replicate_kind,
                "block_label": u.block_label,
                "whole_plot_label": u.whole_plot_label,
                "replicate_group": u.replicate_group,
                "placement": u.placement,
                "note": u.note,
                "retired_at": u.retired_at.isoformat() if u.retired_at is not None else None,
                "created_at": u.created_at.isoformat(),
                "updated_at": u.updated_at.isoformat(),
            }
            for u in design_units
        ],
        unit_bindings=[
            {
                "id": str(b.id),
                "unit_id": str(b.unit_id),
                "run_id": str(b.run_id),
                "bound_at": b.bound_at.isoformat() if b.bound_at is not None else None,
                "unbound_at": b.unbound_at.isoformat() if b.unbound_at is not None else None,
                "created_at": b.created_at.isoformat(),
            }
            for b in unit_bindings
        ],
        conditions=[
            {
                "id": str(c.id),
                "unit_id": str(c.unit_id),
                "binding_id": str(c.binding_id) if c.binding_id is not None else None,
                "factor_id": str(c.factor_id),
                "factor_version_id": str(c.factor_version_id),
                "kind": c.kind,
                "value_numeric": _decimal_text(c.value_numeric),
                "value_categorical": c.value_categorical,
                "provenance": c.provenance,
                "reason": c.reason,
                "actor_name": c.actor_name,
                "superseded_at": (
                    c.superseded_at.isoformat() if c.superseded_at is not None else None
                ),
                "created_at": c.created_at.isoformat(),
            }
            for c in conditions
        ],
        reference_runs=[
            {
                "id": str(r.id),
                "run_id": str(r.run_id),
                "label": r.label,
                "position": r.position,
                "added_at": r.added_at.isoformat(),
                "removed_at": r.removed_at.isoformat() if r.removed_at is not None else None,
            }
            for r in reference_runs
        ],
        analysis_plans=[
            {
                "id": str(p.id),
                "revision": p.revision,
                "document": p.document,
                "document_digest": p.document_digest,
                "convention_version_id": str(p.convention_version_id),
                "has_control": p.has_control,
                "cause": p.cause,
                "first_use_operation": p.first_use_operation,
                "after_results": p.after_results,
                "results_evidence": p.results_evidence,
                "correction": p.correction,
                "correction_evidence": p.correction_evidence,
                "reason": p.reason,
                "created_at": p.created_at.isoformat(),
                "factor_codings": [
                    {
                        "factor_id": str(fc.factor_id),
                        "control_name": fc.control_name,
                        "control_value": fc.control_value,
                        "coding": fc.coding,
                        "stratum": fc.stratum,
                        "model_factor": fc.model_factor,
                    }
                    for fc in p.factor_codings
                ],
                "interaction": (
                    {
                        "first_factor_id": str(p.interaction.first_factor_id),
                        "second_factor_id": str(p.interaction.second_factor_id),
                    }
                    if p.interaction is not None
                    else None
                ),
                "equivalence_targets": [
                    {
                        "response_id": str(et.response_id),
                        "factor_id": str(et.factor_id),
                        "level": et.level,
                        "reference_level": et.reference_level,
                        "analysis_scale": et.analysis_scale,
                        "low": et.low,
                        "high": et.high,
                        "ratio_low": et.ratio_low,
                        "ratio_high": et.ratio_high,
                        "after_results": et.after_results,
                    }
                    for et in sorted(
                        p.equivalence_targets,
                        key=lambda item: (
                            str(item.response_id),
                            str(item.factor_id),
                            "" if item.level is None else str(item.level),
                            "" if item.reference_level is None else str(item.reference_level),
                        ),
                    )
                ],
                "response_limits": [
                    {
                        "response_id": str(rl.response_id),
                        "analysis_scale": rl.analysis_scale,
                        "lower": rl.lower,
                        "upper": rl.upper,
                        "after_results": rl.after_results,
                    }
                    for rl in sorted(p.response_limits, key=lambda item: str(item.response_id))
                ],
            }
            for p in plans
        ],
        completion_snapshots=[
            {
                "id": str(s.id),
                "record_revision": s.record_revision,
                "context_revision": s.context_revision,
                "conclusion": s.conclusion,
                "actor_name": s.actor_name,
                "reason": s.reason,
                "context_snapshot": s.context_snapshot,
                "response_manifest": s.response_manifest,
                "digest": s.digest,
                "created_at": s.created_at.isoformat(),
            }
            for s in snapshots
        ],
        response_definitions=[
            {
                "id": str(d.id),
                "label": d.label,
                "position": d.position,
                "objective": d.objective,
                "target_value": _decimal_text(d.target_value),
                "range_low": _decimal_text(d.range_low),
                "range_high": _decimal_text(d.range_high),
                "is_primary": d.is_primary,
                "analysis_scale": d.analysis_scale,
                "quantity": d.quantity,
                "retired_at": d.retired_at.isoformat() if d.retired_at is not None else None,
                "created_at": d.created_at.isoformat(),
                "updated_at": d.updated_at.isoformat(),
            }
            for d in response_defs
        ],
        response_spec_versions=[
            {
                "id": str(sv.id),
                "response_id": str(sv.response_id),
                "version": sv.version,
                "spec": sv.spec,
                "choices": sv.choices,
                "spec_digest": sv.spec_digest,
                "method": sv.method,
                "metric_id": str(sv.metric_id) if sv.metric_id is not None else None,
                "output_unit_id": (
                    str(sv.output_unit_id) if sv.output_unit_id is not None else None
                ),
                "output_dimensionless": sv.output_dimensionless,
                "created_at": sv.created_at.isoformat(),
            }
            for sv in spec_versions
        ],
        response_results=[
            {
                "id": str(ptr.id),
                "response_id": str(ptr.response_id),
                "run_id": str(ptr.run_id),
                "spec_version_id": str(ptr.spec_version_id),
                "spec_version": ptr.spec_version,
                "analysis_run_id": str(ptr.analysis_run_id),
                "analysis_result_id": str(ptr.analysis_result_id),
                "input_manifest_id": str(ptr.input_manifest_id),
                "method": ptr.method,
                "method_version": arun.method_version,
                "implementation_digest": ptr.implementation_digest,
                "run_data_revision": ptr.run_data_revision,
                "catalogue_epoch": ptr.catalogue_epoch,
                "plan_digest": ptr.plan_digest,
                "published_at": ptr.published_at.isoformat(),
                "scalar_outputs": ares.scalar_outputs,
                "window_outputs": ares.window_outputs,
                "warnings": ares.warnings,
            }
            for ptr, ares, arun in response_results
        ],
    )
