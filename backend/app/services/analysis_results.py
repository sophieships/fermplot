"""Service boundary for running and persisting analysis results."""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import cast
from uuid import UUID, uuid4

from sqlalchemy.orm import Session, load_only

from app.core.calculations import BioprocessCalculator
from app.core.measurement_identity import measurement_metric_identity, metric_filter
from app.core.quality import (
    DEFAULT_QUALITY_FILTER,
    normalize_quality_filter,
    quality_matches_filter,
)
from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    AnalysisRunStatus,
    Measurement,
    MeasurementType,
    Run,
    UploadedFile,
)
from app.services.audit_context import AuditContext
from app.services.audit_snapshots import (
    AnalysisResultSpec,
    AnalysisVariableSnapshot,
    AnalysisVariableState,
    AnalysisWarning,
    AnalysisWarningCode,
    AnalysisMethodVersion,
    JsonValue,
    analysis_warning_snapshot,
    json_safe,
)
from app.services.analysis_methods import (
    GrowthMethod,
    PeakMethod,
    ProductivityMethod,
    YieldMethod,
)
from app.services.analysis_errors import AnalysisValidationError
from app.services.retained_measurements import measurement_series_statement
from app.services.scientific_catalog import unit_evidence_fingerprints

METHOD_VERSION = AnalysisMethodVersion.BIOPROCESS_CALCULATOR_V2
ANALYSIS_TYPE = "growth_yield_productivity_peak"
ANALYSIS_ROLES = ("biomass", "product", "substrate", "peak")


@dataclass
class AnalysisExecution:
    """Result of running and persisting a file analysis."""

    analysis_run: AnalysisRun


class AnalysisService:
    """Run existing analysis methods and persist reproducible artifacts."""

    def run_file_analysis(
        self,
        db: Session,
        *,
        file_record: UploadedFile,
        quality_filter: tuple[str, ...] | None,
        parameters: Mapping[str, JsonValue] | None,
        ctx: AuditContext,
        commit: bool = True,
    ) -> AnalysisExecution:
        """Run current file-level analyses and persist their reproducible outputs."""
        workspace_id = _required_workspace_id(file_record, "uploaded file")
        return self._run_analysis(
            db,
            file_record=file_record,
            run_id=None,
            workspace_id=workspace_id,
            quality_filter=quality_filter,
            parameters=parameters,
            ctx=ctx,
            commit=commit,
        )

    def run_run_analysis(
        self,
        db: Session,
        *,
        run_record: Run,
        quality_filter: tuple[str, ...] | None,
        parameters: Mapping[str, JsonValue] | None,
        ctx: AuditContext,
        commit: bool = True,
    ) -> AnalysisExecution:
        """Run current analyses against one run's curated measurements."""
        workspace_id = _required_workspace_id(run_record, "run")
        return self._run_analysis(
            db,
            file_record=None,
            run_id=run_record.id,
            workspace_id=workspace_id,
            quality_filter=quality_filter,
            parameters=parameters,
            ctx=ctx,
            commit=commit,
        )

    def _run_analysis(
        self,
        db: Session,
        *,
        file_record: UploadedFile | None,
        run_id: UUID | None,
        workspace_id: UUID,
        quality_filter: tuple[str, ...] | None,
        parameters: Mapping[str, JsonValue] | None,
        ctx: AuditContext,
        commit: bool,
    ) -> AnalysisExecution:
        """Run current analyses and persist their reproducible outputs."""
        effective_quality_filter = normalize_quality_filter(
            quality_filter,
            default=DEFAULT_QUALITY_FILTER,
        )
        role_metrics = self.metrics_by_role(db)
        rows = self._measurement_rows(
            db,
            file_id=str(file_record.id) if file_record is not None else None,
            run_id=run_id,
            workspace_id=workspace_id,
            metrics=[metric for metrics in role_metrics.values() for metric in metrics],
        )
        if not rows:
            raise AnalysisValidationError("No measurement data found for analysis input")
        series, excluded = self._group_measurements_by_series(rows, effective_quality_filter)

        selected_variables: dict[str, AnalysisVariableSnapshot] = {}
        warnings = _ineligible_observation_warnings(excluded)
        calculator = BioprocessCalculator()
        result_specs: list[AnalysisResultSpec] = []

        available_roles: dict[str, AnalysisVariableState] = {}
        excluded_codes = {code for code, _name, _reason in excluded}
        for role, metrics in role_metrics.items():
            variable, warning = _select_role_series(
                role,
                [str(metric.code) for metric in metrics],
                series,
                excluded_codes=excluded_codes,
            )
            if variable is not None:
                available_roles[role] = variable
            if warning is not None:
                warnings.append(warning)

        for method in (
            GrowthMethod(calculator),
            YieldMethod(calculator),
            ProductivityMethod(calculator),
            PeakMethod(calculator),
        ):
            method_result = method.run(available_roles)
            selected_variables.update(method_result.selected_variables)
            result_specs.extend(method_result.result_specs)
            warnings.extend(method_result.warnings)

        analysis_run = self._persist(
            db,
            file_record=file_record,
            requested_run_id=run_id,
            workspace_id=workspace_id,
            quality_filter=effective_quality_filter,
            parameters=parameters,
            variables={
                f"{code}:{acquisition}": variable
                for code, by_acquisition in series.items()
                for acquisition, variable in by_acquisition.items()
            },
            selected_variables=selected_variables,
            warnings=warnings,
            result_specs=result_specs,
            ctx=ctx,
            commit=commit,
        )
        return AnalysisExecution(analysis_run=analysis_run)

    def _measurement_rows(
        self,
        db: Session,
        file_id: str | None,
        run_id: UUID | None,
        workspace_id: UUID,
        metrics: Sequence[MeasurementType],
    ) -> Sequence[tuple[Measurement, MeasurementType | None, str | None]]:
        if file_id is None and run_id is None:
            raise AnalysisValidationError("Analysis requires file_id or run_id")
        filters = [
            Measurement.workspace_id == workspace_id,
            metric_filter(
                [str(metric.code) for metric in metrics], [metric.id for metric in metrics]
            ),
        ]
        if file_id is not None:
            filters.append(Measurement.file_id == file_id)
        if run_id is not None:
            filters.append(Measurement.run_id == run_id)
        # Quality stays out of SQL: it must not decide how many eligible series a metric has.
        domain = measurement_series_statement(
            filters, unit_fingerprints=unit_evidence_fingerprints(db)
        ).subquery()
        return (
            db.query(Measurement, MeasurementType, domain.c.ineligibility_reason)
            .options(
                load_only(
                    Measurement.id,
                    Measurement.run_id,
                    Measurement.acquisition_id,
                    Measurement.quality,
                    Measurement.time_hours,
                    Measurement.value_numeric,
                    Measurement.measurement_metadata,
                    raiseload=True,
                )
            )
            .select_from(Measurement)
            .join(domain, domain.c.measurement_id == Measurement.id)
            .outerjoin(MeasurementType, Measurement.measurement_type_id == MeasurementType.id)
            .order_by(Measurement.time_hours)
            .all()
        )

    def metrics_by_role(self, db: Session) -> dict[str, list[MeasurementType]]:
        """Return the active catalogue metrics that can fill each analysis role."""
        metrics = (
            db.query(MeasurementType)
            .filter(
                MeasurementType.analysis_role.in_(ANALYSIS_ROLES),
                MeasurementType.is_active == True,  # noqa: E712
            )
            .order_by(MeasurementType.name)
            .all()
        )
        return {
            role: [metric for metric in metrics if metric.analysis_role == role]
            for role in ANALYSIS_ROLES
        }

    def _group_measurements_by_series(
        self,
        rows: Sequence[tuple[Measurement, MeasurementType | None, str | None]],
        allowed_qualities: tuple[str, ...] | None,
    ) -> tuple[dict[str, dict[str, AnalysisVariableState]], Counter[tuple[str, str, str]]]:
        """Group eligible rows by metric and acquisition and count the rest by reason.

        A series exists once it has an eligible row, whatever that row's quality or value.
        """
        series: dict[str, dict[str, AnalysisVariableState]] = {}
        excluded: Counter[tuple[str, str, str]] = Counter()
        for measurement, metric, reason in rows:
            identity = measurement_metric_identity((measurement, metric))
            code = str(identity.variable_name)
            display_name = identity.variable_display_name or code
            if reason is not None:
                excluded[(code, display_name, reason)] += 1
                continue
            variable = series.setdefault(code, {}).setdefault(
                str(measurement.acquisition_id),
                {
                    "code": code,
                    "times": [],
                    "values": [],
                    "measurement_ids": [],
                    "display_name": display_name,
                    "unit": None,
                    "units": [],
                    "method": getattr(metric, "method", None),
                    "basis": getattr(metric, "basis", None),
                    "qualities": [],
                    "measurement_type_id": getattr(metric, "id", None),
                    "run_id": getattr(measurement, "run_id", None),
                },
            )
            if not quality_matches_filter(
                getattr(measurement, "quality", "good"),
                allowed_qualities,
            ):
                continue
            if measurement.time_hours is None or measurement.value_numeric is None:
                continue
            variable["times"].append(measurement.time_hours)
            variable["values"].append(measurement.value_numeric)
            variable["qualities"].append(getattr(measurement, "quality", "good"))
            if identity.unit is not None and identity.unit not in variable["units"]:
                variable["units"].append(identity.unit)
            observed_units = variable["units"]
            variable["unit"] = observed_units[0] if len(observed_units) == 1 else None
            measurement_id = getattr(measurement, "id", None)
            if measurement_id is not None:
                variable["measurement_ids"].append(str(measurement_id))
        return series, excluded

    def _persist(
        self,
        db: Session,
        *,
        file_record: UploadedFile | None,
        requested_run_id: UUID | None,
        workspace_id: UUID,
        quality_filter: tuple[str, ...] | None,
        parameters: Mapping[str, JsonValue] | None,
        variables: Mapping[str, AnalysisVariableState],
        selected_variables: Mapping[str, AnalysisVariableSnapshot],
        warnings: list[AnalysisWarning],
        result_specs: list[AnalysisResultSpec],
        ctx: AuditContext,
        commit: bool,
    ) -> AnalysisRun:
        measurement_ids = sorted(
            {
                measurement_id
                for variable in variables.values()
                for measurement_id in variable["measurement_ids"]
            }
        )
        run_ids = [
            run_id
            for variable in variables.values()
            for run_id in [variable.get("run_id")]
            if run_id is not None
        ]
        persisted_run_id = requested_run_id or (run_ids[0] if run_ids else None)
        input_query: dict[str, JsonValue] = {
            "source": "run" if persisted_run_id is not None else "uploaded_file",
        }
        if file_record is not None:
            input_query["file_id"] = str(file_record.id)
        if persisted_run_id is not None:
            input_query["run_id"] = str(persisted_run_id)

        analysis_run = AnalysisRun(
            id=uuid4(),
            workspace_id=workspace_id,
            uploaded_file_id=file_record.id if file_record is not None else None,
            run_id=persisted_run_id,
            analysis_type=ANALYSIS_TYPE,
            method_version=METHOD_VERSION.value,
            parameters=json_safe(parameters or {}),
            input_query=input_query,
            input_measurement_ids=measurement_ids,
            quality_filter=list(quality_filter) if quality_filter is not None else None,
            selected_variables=json_safe(selected_variables),
            warnings=warnings,
            status=AnalysisRunStatus.COMPLETED,
            created_by=ctx.actor_name,
        )
        db.add(analysis_run)
        db.flush()

        for spec in result_specs:
            result = AnalysisResult(
                id=uuid4(),
                analysis_run_id=analysis_run.id,
                result_type=spec["result_type"],
                measurement_type_id=spec.get("measurement_type_id"),
                variable_code=spec.get("variable_code"),
                variable_display_name=spec.get("variable_display_name"),
                scalar_outputs=json_safe(spec.get("scalar_outputs")),
                series_outputs=json_safe(spec.get("series_outputs")),
                window_outputs=json_safe(spec.get("window_outputs")),
                warnings=spec.get("warnings") or [],
            )
            analysis_run.results.append(result)
            db.add(result)

        if commit:
            db.commit()
        return analysis_run


def _select_role_series(
    role: str,
    codes: Sequence[str],
    series: Mapping[str, Mapping[str, AnalysisVariableState]],
    *,
    excluded_codes: set[str],
) -> tuple[AnalysisVariableState | None, AnalysisWarning | None]:
    """Return the role's one eligible series, or withhold the role with a warning."""
    for code in codes:
        candidates = series.get(code)
        if not candidates:
            continue
        if len(candidates) > 1:
            display_name = next(iter(candidates.values()))["display_name"]
            return None, analysis_warning_snapshot(
                code=AnalysisWarningCode.MULTIPLE_SERIES,
                message=(
                    f"{role.capitalize()} analysis was withheld: {display_name} has "
                    f"{len(candidates)} eligible series."
                ),
                detail={"role": role, "variable_code": code, "series_count": len(candidates)},
            )
        (variable,) = candidates.values()
        return (variable if variable["values"] else None), None
    withheld_codes = [code for code in codes if code in excluded_codes]
    if not withheld_codes:
        return None, None
    return None, analysis_warning_snapshot(
        code=AnalysisWarningCode.NO_ELIGIBLE_SERIES,
        message=f"{role.capitalize()} analysis was withheld: no eligible series.",
        detail={
            "role": role,
            "variable_codes": cast(JsonValue, withheld_codes),
            "series_count": 0,
        },
    )


def _ineligible_observation_warnings(
    excluded: Counter[tuple[str, str, str]],
) -> list[AnalysisWarning]:
    """One warning per metric and ineligibility reason that excluded measurements."""
    return [
        analysis_warning_snapshot(
            code=AnalysisWarningCode.INELIGIBLE_OBSERVATIONS,
            message=(
                f"{count} {display_name} measurement{'' if count == 1 else 's'} excluded from "
                f"analysis: {reason.replace('_', ' ')}."
            ),
            detail={"variable_code": code, "reason": reason, "count": count},
        )
        for (code, display_name, reason), count in sorted(excluded.items())
    ]


def _required_workspace_id(record: object, label: str) -> UUID:
    """Return a parent-derived workspace or reject an unowned analysis input."""
    workspace_id = getattr(record, "workspace_id", None)
    if workspace_id is None:
        raise AnalysisValidationError(f"Analysis {label} has no workspace owner")
    return UUID(str(workspace_id))
