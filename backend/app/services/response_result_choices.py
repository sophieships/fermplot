"""Freeze choices for one published scalar in its scientific input snapshot."""

from datetime import datetime
from typing import Any, cast
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import DateTime, or_, select
from sqlalchemy import cast as sql_cast
from sqlalchemy.orm import Session

from app.core.choice_records import choice_record, person_origin
from app.models.analysis_conventions import AnalysisConventionVersion
from app.models.analysis_plans import ExperimentAnalysisPlanRevision
from app.models.domain import (
    AuditLog,
    ExperimentResponseSpecVersion,
    Job,
    Run,
    RunEvent,
    RunVolumeSource,
    TargetType,
)
from app.schemas.analysis_choice_records import (
    ChoiceFact,
    ChoiceRecord,
    ConventionOrigin,
    DefaultOrigin,
    GuaranteeOrigin,
    PersonOrigin,
)
from app.schemas.analysis_conventions import AnalysisConventionsV1
from app.schemas.retained_balance import BalanceSnapshotContext
from app.schemas.retained_inputs import ScalarSnapshotContext
from app.services.balance.evaluator import BalanceResult
from app.services.response_spec_choices import specification_choices, version_choices


def _run_person(origin: dict[str, Any]) -> PersonOrigin:
    return person_origin(
        origin["actor"], UUID(origin["principal_id"]), datetime.fromisoformat(origin["at"]), "run"
    )


def _time_origin(
    db: Session, context: ScalarSnapshotContext | BalanceSnapshotContext
) -> ChoiceRecord | None:
    timestamp = context.run_origin_ts_utc
    if timestamp is None:
        return None
    if context.run_origin_kind == "derived":
        return choice_record(
            "run_time_origin", timestamp.isoformat(), facts={"declared_run_origin": None}
        )
    audit = AuditLog
    row = db.execute(
        select(audit.actor, audit.principal_id, audit.event_time)
        .where(
            audit.workspace_id == context.workspace_id,
            audit.target_type == TargetType.RUN,
            audit.target_id == str(context.run_id),
            audit.principal_id.is_not(None),
            audit.after_json["origin_kind"].astext == "declared",
            sql_cast(audit.after_json["origin_ts_utc"].astext, DateTime(timezone=True))
            == timestamp,
            or_(
                audit.before_json["origin_kind"].astext.is_distinct_from("declared"),
                audit.before_json["origin_ts_utc"].astext.is_distinct_from(
                    audit.after_json["origin_ts_utc"].astext
                ),
            ),
        )
        .order_by(audit.id.desc())
        .limit(1)
    ).one_or_none()
    origin = (
        person_origin(row.actor, cast(UUID, row.principal_id), row.event_time, "run")
        if row is not None
        else GuaranteeOrigin(kind="guarantee")
    )
    return choice_record("run_time_origin", timestamp.isoformat(), origin)


def _event_choices(db: Session, context: ScalarSnapshotContext) -> list[ChoiceRecord]:
    window = context.spec.selection.window
    if window.kind != "event":
        return []
    event_id = context.window.evidence.get("instance_id")
    if event_id is None and window.event.policy == "explicit_per_run:v1":
        event_id = next(
            (
                str(binding.event_id)
                for binding in window.event.bindings
                if binding.run_id == context.run_id
            ),
            None,
        )
    if not isinstance(event_id, str):
        return []
    event = db.scalar(
        select(RunEvent).where(RunEvent.id == UUID(event_id), RunEvent.run_id == context.run_id)
    )
    if event is None:
        return []
    stamp = event.kind_origin
    kind_origin = (
        _run_person(stamp)
        if stamp["kind"] == "person"
        else DefaultOrigin(
            kind="default",
            rule_id=stamp["rule_id"],
            rule_version=stamp["version"],
            facts=[ChoiceFact(name="event_source_label", value=stamp["source_label"])],
        )
    )
    audit = AuditLog
    authored = db.execute(
        select(audit.actor, audit.principal_id, audit.event_time)
        .where(
            audit.workspace_id == context.workspace_id,
            audit.target_type == TargetType.RUN_EVENT,
            audit.target_id == event_id,
            audit.principal_id.is_not(None),
            audit.after_json["event_type"].astext == event.event_type,
        )
        .limit(1)
    ).one_or_none()
    label_origin = (
        person_origin(authored.actor, cast(UUID, authored.principal_id), authored.event_time, "run")
        if authored is not None
        else None
    )
    return [
        choice_record("event_type", event.event_type, label_origin),
        choice_record("event_kind", event.event_kind, kind_origin),
    ]


def _rate_convention(db: Session, version: ExperimentResponseSpecVersion) -> ChoiceRecord | None:
    plan = ExperimentAnalysisPlanRevision
    convention = db.scalar(
        select(AnalysisConventionVersion)
        .join(plan, plan.convention_version_id == AnalysisConventionVersion.id)
        .where(
            plan.workspace_id == version.workspace_id, plan.experiment_id == version.experiment_id
        )
        .order_by(plan.revision.desc())
        .limit(1)
    )
    if convention is None:
        return None
    values = AnalysisConventionsV1.model_validate(convention.document)
    return choice_record(
        "effects_test_level_and_power",
        {"test_level": values.test_level, "power": values.power},
        ConventionOrigin(kind="convention", version=convention.version),
    )


def _operation_mode(db: Session, run_id: UUID) -> ChoiceRecord | None:
    run = db.get_one(Run, run_id)
    stamp = run.operation_mode_origin
    if stamp is None:
        return None
    origin = _run_person(stamp) if stamp["kind"] == "person" else None
    return choice_record("operation_mode", run.operation_mode, origin)


def quantity_choices(
    db: Session, version_id: UUID, spec: dict[str, Any], metric_code: str | None = None
) -> list[ChoiceRecord]:
    job = db.get_one(Job, version_id)
    authored = person_origin(job.actor_name, job.principal_id, job.created_at, "run")
    return specification_choices(spec, authored, metric_code=metric_code)


def result_choices(
    db: Session, spec_version_id: UUID, context: ScalarSnapshotContext, *, run_quantity: bool
) -> list[ChoiceRecord]:
    """Combine authored choices, resolved facts, and guarantees for this execution."""
    version = None
    if run_quantity:
        choices = quantity_choices(
            db, spec_version_id, context.spec.model_dump(mode="json"), str(context.metric["code"])
        )
    else:
        version = db.get_one(ExperimentResponseSpecVersion, spec_version_id)
        choices = version_choices(version)
    for index, record in enumerate(choices):
        if record.key == "response_acquisition" and isinstance(record.origin, DefaultOrigin):
            fact = ChoiceFact(
                name="acquisition_eligibility",
                value={
                    "eligible_count": context.eligible_acquisition_count,
                    "selected_id": str(context.acquisition.id) if context.acquisition else None,
                },
            )
            choices[index] = record.model_copy(
                update={"origin": record.origin.model_copy(update={"facts": [fact]})}
            )
    method = context.spec.calculation.method
    choices.extend(
        [
            choice_record("one_definition_per_response", context.spec.selection.missing_policy),
            choice_record(
                "result_method_and_version",
                {
                    "method": method,
                    "evaluator_version": context.result.evaluator_version,
                },
            ),
        ]
    )
    if method in {"last:v1", "event_value:v1"}:
        choices.append(choice_record("technical_replicates_in_response", True))
    if context.spec.input.source_kind == "measurements":
        choices.append(choice_record("raw_reading_immutable", True))
    choices.extend(_event_choices(db, context))
    time_origin = _time_origin(db, context)
    if time_origin is not None:
        choices.append(time_origin)
    if (mode := _operation_mode(db, context.run_id)) is not None:
        choices.append(mode)
    if (
        version is not None
        and method == "rate:v1"
        and (convention := _rate_convention(db, version)) is not None
    ):
        choices.append(convention)
    return choices


def balance_result_choices(
    db: Session,
    version: ExperimentResponseSpecVersion | None,
    context: BalanceSnapshotContext,
    result: BalanceResult,
) -> list[ChoiceRecord]:
    """Freeze authored balance choices and the per-input acquisition evidence."""
    if version is None:
        assert context.spec_version_id is not None
        choices = quantity_choices(
            db, context.spec_version_id, context.spec.model_dump(mode="json")
        )
    else:
        choices = version_choices(version)
    eligibility: dict[str, JsonValue] = {
        role: {
            "eligible_count": item.eligible_acquisition_count,
            "selected_id": str(item.acquisition.id) if item.acquisition else None,
        }
        for role, item in context.inputs.items()
    }
    for index, record in enumerate(choices):
        if record.key == "response_acquisition" and isinstance(record.origin, DefaultOrigin):
            choices[index] = choice_record(
                record.key, record.value, facts={"acquisition_eligibility": eligibility}
            )
    choices.append(
        choice_record(
            "result_method_and_version",
            {"method": result.method, "evaluator_version": result.evaluator_version},
        )
    )
    if (time_origin := _time_origin(db, context)) is not None:
        choices.append(time_origin)
    if (mode := _operation_mode(db, context.run_id)) is not None:
        choices.append(mode)
    if "run.volume" in context.run_fact_inputs:
        volume = db.scalars(
            select(RunVolumeSource).where(RunVolumeSource.run_id == context.run_id)
        ).one()
        choices.append(
            choice_record(
                "working_volume_source",
                context.run_facts["volume"],
                person_origin(volume.actor_name, volume.principal_id, volume.declared_at, "run"),
            )
        )
    if result.sample_order_assumption is not None:
        choices.append(choice_record("sample_order", context.run_facts["sample_order_default"]))
    return choices
