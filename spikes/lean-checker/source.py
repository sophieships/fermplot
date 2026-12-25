"""Independent retained-scalar input projection for a fixed experimental snapshot."""

from hashlib import sha256
from math import isfinite
from uuid import UUID

from app.models import domain as m
from app.models.analysis_conventions import AnalysisConventionVersion
from app.models.analysis_plans import ExperimentAnalysisPlanRevision as Revision
from app.schemas.experiment_responses import RESPONSE_SPEC
from app.services.pilot_catalogue_plans import registered_plan
from app.services.response_input_digests import ResponseCatalogue, plan_approval_digest
from sqlalchemy import select
from sqlalchemy.orm import Session

EVALUATOR = sha256(b"evaluator:3").hexdigest()
RESOLVER = sha256(b"resolver:12").hexdigest()


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _scalar(cell, run, spec, pilot, digests):
    _require(cell is not None, f"missing retained response for {run.id}")
    pointer, execution, result, manifest = cell
    ctx, scalar = manifest.context, result.scalar_outputs
    _require(
        pointer.spec_version_id == spec.id and pointer.spec_version == spec.version
        and pointer.method == execution.method_version == scalar["method"] == spec.method
        and pointer.implementation_digest == scalar["implementation_digest"] == EVALUATOR
        and ctx["resolver_implementation_digest"] == RESOLVER
        and pointer.run_data_revision == run.data_revision
        and ctx["run_revision"] == str(run.data_revision)
        and manifest.run_id == execution.run_id == run.id
        and ctx["run_id"] == scalar["run_id"] == str(run.id)
        and ctx["workspace_id"] == str(run.workspace_id)
        and ctx["spec"] == execution.parameters == spec.spec
        and pointer.catalogue_epoch == ctx["catalogue_epoch"] == pilot.catalogue_epoch
        and ctx["plan"]["catalogue_digest"] == pilot.catalogue_digest
        and pointer.plan_registration_id == pilot.id
        and pointer.plan_digest == ctx["plan"]["plan_digest"] == pilot.plan_digest
        and result.analysis_run_id == execution.id
        and (result.catalogue_digest, result.plan_approval_digest) == digests,
        f"stale or inconsistent retained inputs for {run.id}",
    )
    _require(
        result.result_type == "scientific_scalar" and result.measurement_type_id == spec.metric_id
        and ctx["result"] == scalar and ctx.get("censoring_bounds") is None
        and not ctx["resolver_exclusions"].get("result_censored")
        and scalar["outcome"] == "value" and isfinite(scalar["value"]),
        f"unavailable retained scalar for {run.id}",
    )
    return {
        "value": float(scalar["value"]), "result": str(result.id), "execution": str(execution.id),
        "manifest": str(manifest.id), "root": manifest.root_sha256,
    }


def snapshot(db: Session, workspace_id: UUID, experiment_id: UUID) -> dict:
    """Read one active study using the caller’s transaction."""

    def scoped(table, **fields):
        return select(table).filter_by(workspace_id=workspace_id, experiment_id=experiment_id, **fields)

    def active(table):
        return db.scalars(scoped(table, retired_at=None).order_by(table.position, table.id)).all()

    def latest(table, **fields):
        row = db.scalar(scoped(table, **fields).order_by(table.version.desc()).limit(1))
        _require(row is not None, f"missing {table.__tablename__}")
        return row

    study = db.scalar(select(m.Experiment).filter_by(id=experiment_id, workspace_id=workspace_id))
    _require(study and study.status == "active", "inactive or absent study")
    plan = db.scalar(scoped(Revision).order_by(Revision.revision.desc()).limit(1))
    _require(plan and plan.document == {"schema_version": 1, "effects_model": "full_quadratic"}
             and not plan.interaction and not plan.equivalence_targets
             and not any(c.coding or c.stratum or c.model_factor for c in plan.factor_codings),
             "expected a full quadratic with no additional declarations")
    convention = db.get(AnalysisConventionVersion, plan.convention_version_id)
    responses = active(m.ExperimentResponseDefinition)
    _require(len(responses) == len(plan.response_limits) == 1, "expected one response and limit")
    response, limit = responses[0], plan.response_limits[0]
    _require(response.objective in {"maximize", "minimize"}, "expected an optimization objective")
    _require(limit.response_id == response.id and response.analysis_scale == limit.analysis_scale == "raw"
             and (limit.lower is None) != (limit.upper is None), "expected a one-sided raw limit")
    side = "upper" if limit.lower is None else "lower"
    spec = latest(m.ExperimentResponseSpecVersion, response_id=response.id)
    _require(spec.method == spec.spec["calculation"]["method"] == "max:v1"
             and spec.spec["input"]["source_kind"] == "measurements"
             and spec.output_unit_id and spec.spec["output"]["unit_id"] == str(spec.output_unit_id),
             "expected a measurement maximum with a reporting unit")
    pilot = db.scalar(select(m.PilotCatalogueRegistration).join(m.ActivePilotCataloguePlan))
    _require(pilot and pilot.catalogue_epoch == db.scalar(select(m.ScientificCatalogEpoch.revision)),
             "absent or stale catalog registration")
    definition = RESPONSE_SPEC.validate_python(spec.spec)
    metric = definition.input.metric_id
    approval = next((a for a in registered_plan(pilot).metrics if a.metric_id == metric), None)
    _require(approval is not None, f"missing metric approval for {metric}")
    digests = (ResponseCatalogue.load(db).digest(definition, approval),
               plan_approval_digest(definition, approval, None))
    symbol = db.get_one(m.Unit, spec.output_unit_id).symbol

    factors = active(m.FactorDefinition)
    versions = [latest(m.FactorDefinitionVersion, factor_id=f.id) for f in factors]
    _require(len(factors) == 3 and all(v.kind == "numeric" and v.dimensionless for v in versions),
             "expected three dimensionless numeric factors")
    assignments = scoped(m.ConditionAssignment, kind="planned", superseded_at=None)
    planned = {(c.unit_id, c.factor_version_id): c.value_numeric for c in db.scalars(assignments)}
    homes = {run.id: run for run in db.scalars(scoped(m.Run))}
    units = active(m.ExperimentDesignUnit)
    _require(homes and homes.keys() == {u.current_run_id for u in units}, "incomplete unit bindings")
    pointer = m.ExperimentResponseResult
    execution, result, manifest = m.AnalysisRun, m.AnalysisResult, m.ScientificInputManifest
    results = (
        scoped(pointer, response_id=response.id).add_columns(execution, result, manifest)
        .join(execution, execution.id == pointer.analysis_run_id)
        .join(result, result.id == pointer.analysis_result_id)
        .join(manifest, manifest.id == pointer.input_manifest_id)
    )
    cells = {cell[0].run_id: cell for cell in db.execute(results)}
    runs = []
    for u in units:
        run = homes[u.current_run_id]
        _require(u.block_label is None and u.whole_plot_label is None, "blocked design")
        role = "validation" if u.design_role == "validation" else u.sample_role
        if run.status == "archived":
            role = "archived"
        row = {
            "id": str(run.id), "revision": run.data_revision, "unit": str(u.id), "role": role,
            "status": run.status, "design_role": u.design_role, "sample_role": u.sample_role,
            "kind": u.replicate_kind, "group": u.replicate_group,
        }
        if role not in {"archived", "validation", "blank"}:
            _require(role in {"treatment", "control"} and u.replicate_kind in {"independent", "grouped"},
                     f"unsupported sample or replicate declaration for {run.id}")
            levels = [planned.get((u.id, v.id)) for v in versions]
            _require(None not in levels, f"missing or outdated planned levels for {u.id}")
            row["levels"] = [format(x, "f") for x in levels]
            row.update(_scalar(cells.get(run.id), run, spec, pilot, digests))
        runs.append(row)
    ref = m.ExperimentReferenceRun
    for link in db.scalars(scoped(ref, removed_at=None).order_by(ref.position, ref.id)):
        runs.append({"id": str(link.run_id), "role": "reference", "link": str(link.id)})
    return {
        "id": str(study.id), "workspace": str(workspace_id), "revision": plan.revision,
        "record_revision": str(study.record_revision), "context_revision": str(study.context_revision),
        "plan": str(plan.id), "plan_digest": plan.document_digest,
        "convention": convention.version, "confidence": str(convention.document["confidence_level"]),
        "model": plan.document["effects_model"], "response": str(response.id),
        "objective": response.objective, "scale": response.analysis_scale,
        "spec": str(spec.id), "method": spec.method, "unit": str(spec.output_unit_id),
        "symbol": symbol, "side": side, "limit": getattr(limit, side),
        "factors": [(str(v.factor_id), v.name, "1") for v in versions],
        "factor_versions": [str(v.id) for v in versions], "runs": runs,
    }
