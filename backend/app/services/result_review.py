"""Compare the original selection with current evidence in one read-only snapshot."""

from dataclasses import dataclass
from uuid import UUID

from pydantic import TypeAdapter, ValidationError
from sqlalchemy.orm import Session

from app.db.database import engine, scientific_read_session
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import ArtifactVersion
from app.portable.fermplot.draft import Draft, DraftScopeError, RunPin, comparison_requests
from app.portable.fermplot.study import COMPARISON_GUIDANCE
from app.schemas.artifacts import KpiSpec
from app.schemas.auth import Principal
from app.schemas.effects_artifacts import EffectsSpec
from app.schemas.prepared_study import PreparedRun, PreparedStudy
from app.schemas.result_review import DraftReview, ResultReview, ReviewNote, ReviewRun, SavedReview
from app.services.artifact_effects import load_effects_artifact
from app.services.artifact_kinds import kpi_payload
from app.services.artifact_preparation import checked_payload
from app.services.artifacts import read_materialization
from app.services.effects.retained import fit_effects
from app.services.prepared_matrix_values import response_cell
from app.services.scientific_queries import build_prepared_study_and_cohort
from app.services.study_summary import summary_exclusion


@dataclass
class _Source:
    kpi: KpiSpec
    effects: EffectsSpec
    condition_kind: str | None
    original: list[UUID]
    pins: dict[UUID, RunPin]
    draft: Draft | None
    changes: list[str]


def _source(db: Session, actor: Principal, request: DraftReview | SavedReview) -> _Source:
    if isinstance(request, DraftReview):
        try:
            draft = Draft.parse_bytes(request.draft_json.encode())
        except (ValueError, RecursionError) as exc:
            message = "Choose a valid JSON draft up to 256 KiB without duplicate fields."
            if isinstance(exc, ValidationError):
                error = exc.errors(include_input=False)[0]
                location = error["loc"]
                cause = error.get("ctx", {}).get("error")
                message = "Rebuild the draft with study.compare()."
                if isinstance(cause, DraftScopeError):
                    message = str(cause)
                elif location == ("selection", "condition_kind"):
                    message += f" {COMPARISON_GUIDANCE}"
                elif location and location[0] in Draft.model_fields:
                    message = f"Check the draft’s {location[0]} field. {message}"
            raise Refusal(RefusalKind.INVALID, "invalid_review_draft", message=message) from exc
        selection = draft.selection
        if selection.source.experiment_id != request.experiment_id:
            raise Refusal(
                RefusalKind.INVALID,
                "review_experiment_mismatch",
                message="Open this draft from its original experiment.",
            )
        pins = {pin.run_id: pin for pin in selection.runs}
        return _Source(
            KpiSpec.model_validate(draft.requests["means"]["spec"]),
            EffectsSpec.model_validate(draft.requests["effects"]["spec"]),
            selection.condition_kind,
            list(pins),
            pins,
            draft,
            [],
        )

    saved = read_materialization(db, actor, request.materialization_id)
    version = db.get_one(ArtifactVersion, saved.version_id)
    manifest = saved.input_manifest
    if version.kind == "kpi:v1" and version.spec.get("by_treatment"):
        frozen = manifest.selection.get("selection")
        condition_kind = frozen.get("condition_kind") if isinstance(frozen, dict) else None
        kpi = KpiSpec.model_validate(version.spec)
        effects = EffectsSpec.model_validate(
            comparison_requests(kpi.query.experiment_id, kpi.response_id)["effects"]["spec"]
        )
    elif version.kind == "effects:v1":
        condition_kind = "planned"
        effects = EffectsSpec.model_validate(version.spec)
        kpi = KpiSpec.model_validate(
            comparison_requests(effects.experiment_id, effects.response_id)["means"]["spec"]
        )
    else:
        raise Refusal(RefusalKind.INVALID, "unsupported_review_kind")

    if manifest.selection.get("cohort_complete") is not True:
        raise Refusal(RefusalKind.CONFLICT, "review_selection_incomplete")
    original = TypeAdapter(list[UUID]).validate_python(manifest.selection["resolved_run_ids"])
    pins = {
        edge.run_id: RunPin(
            run_id=edge.run_id,
            data_revision=str(edge.data_revision),
            analysis_run_id=edge.analysis_run_id,
            analysis_result_id=edge.analysis_result_id,
            input_manifest_id=edge.scientific_input_manifest_id,
        )
        for edge in manifest.dependencies
        if edge.response_id == kpi.response_id and edge.run_id and edge.data_revision is not None
    }
    return _Source(
        kpi, effects, condition_kind, original, pins, None, list(saved.freshness.reasons)
    )


def _changes(source: _Source, study: PreparedStudy) -> list[str]:
    if not source.draft:
        return source.changes
    selected = source.draft.selection
    return [
        name
        for name, changed in (
            ("Experiment record", selected.source.record_revision != study.record_revision),
            (
                "Study design or membership",
                selected.source.context_revision != study.context_revision,
            ),
            ("Response definition", selected.spec_version_id != study.responses[0].spec_version_id),
            ("Catalogue", selected.catalogue_epoch != study.catalogue_epoch),
            (
                "Plan",
                selected.active_plan_id != study.active_plan_id
                or selected.active_plan_digest != study.active_plan_digest,
            ),
        )
        if changed
    ]


def _run(row: PreparedRun, source: _Source, included: set[UUID]) -> ReviewRun:
    spec = source.kpi
    cell = response_cell(row, spec.response_id)
    unit = row.unit
    block = unit.block_label if unit else None
    role = unit.sample_role if unit else None
    exclusion: str | None = summary_exclusion(row, cell)
    if spec.block_label is not None and spec.block_label != block:
        exclusion = "other_block"
    elif spec.sample_role is not None and spec.sample_role != role:
        exclusion = "other_role"
    elif not exclusion and row.id not in included:
        exclusion = "missing_treatment"
    changes = []
    previous = None
    if pin := source.pins.get(row.id):
        if pin.declaration and (
            pin.declaration.kind != (unit.current_replicate_kind if unit else "unplanned")
            or pin.declaration.group != (unit.replicate_group if unit else None)
        ):
            previous = pin.declaration
            changes.append("Replicate declaration")
        if pin.data_revision != row.data_revision:
            changes.append("Run data")
        if (pin.analysis_run_id, pin.analysis_result_id, pin.input_manifest_id) != (
            cell.analysis_run_id,
            cell.analysis_result_id,
            cell.input_manifest_id,
        ):
            changes.append("Retained result")
    return ReviewRun(
        run_id=row.id,
        name=row.name,
        replicate=unit.current_replicate_kind if unit else None,
        group=unit.replicate_group if unit else None,
        role=role,
        draft_declaration=previous,
        block=block,
        exclusion=exclusion,
        freshness=cell.freshness,
        reasons=list(cell.freshness_reasons),
        original_analysis_run_id=pin.analysis_run_id if pin else None,
        analysis_run_id=cell.analysis_run_id,
        analysis_result_id=cell.analysis_result_id,
        input_manifest_id=cell.input_manifest_id,
        changes=changes,
    )


def review_result(actor: Principal, request: DraftReview | SavedReview) -> ResultReview:
    """Keep the original run set intact. Only explicit opt-in permits a different cohort."""
    with scientific_read_session(engine) as db:
        source = _source(db, actor, request)
        spec = source.kpi

        def prepare(run_ids: list[UUID] | None) -> PreparedStudy:
            query = spec.query.model_copy(
                update={
                    "response_ids": [spec.response_id],
                    "run_ids": run_ids,
                    "sort_response_id": None,
                }
            )
            return build_prepared_study_and_cohort(
                db, actor, query, by_treatment=True, whole_cohort=True
            )[0]

        current = prepare(None)
        original = set(source.original)
        outside = {row.id: row.name for row in current.rows if row.id not in original}
        missing = sorted(original.difference(current.resolved_run_ids))
        study = current
        if not request.whole_current and (missing or outside):
            selected = [
                row.id for row in current.rows if row.id in original and row.membership == "home"
            ]
            study = prepare(selected) if selected and not missing else None
        if study and not request.whole_current and set(study.resolved_run_ids) != original:
            raise Refusal(RefusalKind.CONFLICT, "review_selection_incomplete")
        current_kind = (study or current).selection.condition_kind
        if source.condition_kind != "planned" or current_kind != "planned":
            can_preview_whole = (
                source.condition_kind == "planned" and current.selection.condition_kind == "planned"
            )
            guidance = (
                "Only the whole current study has planned conditions for Effects."
                if can_preview_whole
                else COMPARISON_GUIDANCE
            )
            raise Refusal(
                RefusalKind.CONFLICT,
                "review_conditions_unsupported",
                can_preview_whole=can_preview_whole,
                message=(
                    f"The original condition source is {source.condition_kind or 'unknown'}. "
                    f"The current source is {current_kind or 'unavailable'}. {guidance}"
                ),
            )
        loaded = load_effects_artifact(db, actor, source.effects) if study is current else None

    kpi = kpi_payload(study, spec) if study else None
    included = {item.run_id for item in kpi.contributors} if kpi else set()
    effects = fit_effects(loaded.inputs).effects.responses[0] if loaded else None
    draft = source.draft
    review = ResultReview(
        experiment_id=current.experiment_id,
        experiment_name=current.experiment_name,
        response_id=spec.response_id,
        response_label=current.responses[0].label,
        note=ReviewNote(
            question=draft.question,
            intent=draft.intent,
            narrative=draft.narrative,
            factor_version_ids=draft.selection.factor_version_ids,
        )
        if draft
        else None,
        changes=_changes(source, current),
        original=source.original,
        outside=outside,
        missing=missing,
        whole_current=request.whole_current,
        condition_kind=current_kind,
        runs=[_run(row, source, included) for row in study.rows] if study else [],
        kpi=kpi,
        effects=effects,
        effects_factor_version_ids=loaded.factor_version_ids(effects) if loaded and effects else {},
    )
    checked_payload(review.model_dump(mode="json"))
    return review
