"""Service boundary for running and persisting analysis results."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import logging
from typing import cast
from uuid import UUID, uuid4

import numpy as np
from sqlalchemy.orm import Session

from app.core.calculations import BioprocessCalculator
from app.core.measurement_identity import measurement_metric_identity, split_measurement_type_row
from app.core.quality import normalize_quality_filter, quality_matches_filter
from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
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
    AnalysisMethodVersion,
    JsonValue,
)
from app.services.analysis_methods import (
    GrowthMethod,
    PeakMethod,
    ProductivityMethod,
    YieldMethod,
)
from app.services.analysis_errors import AnalysisValidationError

METHOD_VERSION = AnalysisMethodVersion.BIOPROCESS_CALCULATOR_V2
ANALYSIS_TYPE = "growth_yield_productivity_peak"
DEFAULT_QUALITY_FILTER = ("good", "suspect")
logger = logging.getLogger(__name__)


@dataclass
class AnalysisExecution:
    """Result of running and persisting a file analysis."""

    analysis_run: AnalysisRun
    legacy_response: dict[str, JsonValue]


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
        rows = self._measurement_rows(
            db,
            file_id=str(file_record.id) if file_record is not None else None,
            run_id=run_id,
            workspace_id=workspace_id,
            quality_filter=effective_quality_filter,
        )
        variables = self._group_measurements_by_variable(rows, effective_quality_filter)
        if not variables:
            raise AnalysisValidationError("No measurement data found for analysis input")

        selected_variables: dict[str, AnalysisVariableSnapshot] = {}
        warnings: list[AnalysisWarning] = []
        calculator = BioprocessCalculator()
        analyses: dict[str, JsonValue] = {}
        result_specs: list[AnalysisResultSpec] = []

        biomass_codes = self._variable_codes_by_role(db, "biomass")
        product_codes = self._variable_codes_by_role(db, "product")
        substrate_codes = self._variable_codes_by_role(db, "substrate")
        peak_codes = self._variable_codes_by_role(db, "peak")

        role_variables = {
            "biomass": self._find_first_match(variables, biomass_codes),
            "product": self._find_first_match(variables, product_codes),
            "substrate": self._find_first_match(variables, substrate_codes),
            "peak": self._find_first_match(variables, peak_codes),
        }
        available_roles = {
            role: variable for role, variable in role_variables.items() if variable is not None
        }

        for method in (
            GrowthMethod(calculator),
            YieldMethod(calculator),
            ProductivityMethod(calculator),
            PeakMethod(calculator),
        ):
            method_result = method.run(available_roles)
            if method_result.legacy_key and method_result.legacy_payload is not None:
                analyses[method_result.legacy_key] = method_result.legacy_payload
            selected_variables.update(method_result.selected_variables)
            result_specs.extend(method_result.result_specs)
            warnings.extend(method_result.warnings)

        legacy_response: dict[str, JsonValue] = {
            "analyses": analyses,
        }
        if file_record is not None:
            legacy_response["file_id"] = str(file_record.id)
            legacy_response["filename"] = str(file_record.filename)
        if run_id is not None:
            legacy_response["run_id"] = str(run_id)
        analysis_run = self._persist(
            db,
            file_record=file_record,
            requested_run_id=run_id,
            workspace_id=workspace_id,
            quality_filter=effective_quality_filter,
            parameters=parameters,
            variables=variables,
            selected_variables=selected_variables,
            warnings=warnings,
            result_specs=result_specs,
            ctx=ctx,
            commit=commit,
        )
        legacy_response["analysis_run_id"] = str(analysis_run.id)
        return AnalysisExecution(
            analysis_run=analysis_run,
            legacy_response=legacy_response,
        )

    def _measurement_rows(
        self,
        db: Session,
        file_id: str | None,
        run_id: UUID | None,
        workspace_id: UUID,
        quality_filter: tuple[str, ...] | None,
    ) -> Sequence[object]:
        if file_id is None and run_id is None:
            raise AnalysisValidationError("Analysis requires file_id or run_id")
        filters = []
        if file_id is not None:
            filters.append(Measurement.file_id == file_id)
        if run_id is not None:
            filters.append(Measurement.run_id == run_id)
        filters.append(Measurement.workspace_id == workspace_id)
        if quality_filter is not None:
            filters.append(Measurement.quality.in_(quality_filter))
        return (
            db.query(Measurement, MeasurementType)
            .outerjoin(MeasurementType, Measurement.measurement_type_id == MeasurementType.id)
            .filter(*filters)
            .order_by(Measurement.time_hours)
            .all()
        )

    def _variable_codes_by_role(self, db: Session, role: str) -> list[str]:
        types = (
            db.query(MeasurementType)
            .filter(
                MeasurementType.analysis_role == role,
                MeasurementType.is_active == True,  # noqa: E712
            )
            .order_by(MeasurementType.name)
            .all()
        )
        return [str(metric.code) for metric in types]

    def _group_measurements_by_variable(
        self,
        rows: Sequence[object],
        allowed_qualities: tuple[str, ...] | None = None,
    ) -> dict[str, AnalysisVariableState]:
        variables: dict[str, AnalysisVariableState] = {}
        for row in rows:
            measurement, metric = split_measurement_type_row(row)
            if not quality_matches_filter(
                getattr(measurement, "quality", "good"),
                allowed_qualities,
            ):
                continue
            if measurement.time_hours is None or measurement.value_numeric is None:
                continue
            identity = measurement_metric_identity(row)
            if identity.used_metadata_fallback:
                logger.warning(
                    "Using legacy metadata metric identity for analysis measurement",
                    extra={
                        "measurement_id": str(getattr(measurement, "id", "")),
                        "file_id": str(getattr(measurement, "file_id", "")),
                        "variable_name": identity.variable_name,
                    },
                )
            var_name = identity.variable_name
            if not var_name:
                continue
            if var_name not in variables:
                variables[var_name] = {
                    "code": var_name,
                    "times": [],
                    "values": [],
                    "measurement_ids": [],
                    "display_name": identity.variable_display_name or var_name,
                    "unit": identity.unit,
                    "units": [identity.unit] if identity.unit is not None else [],
                    "method": getattr(metric, "method", None),
                    "basis": getattr(metric, "basis", None),
                    "qualities": [],
                    "measurement_type_id": getattr(metric, "id", None),
                    "run_id": getattr(measurement, "run_id", None),
                }
            variables[var_name]["times"].append(measurement.time_hours)
            variables[var_name]["values"].append(measurement.value_numeric)
            variables[var_name]["qualities"].append(getattr(measurement, "quality", "good"))
            if identity.unit is not None and identity.unit not in variables[var_name]["units"]:
                variables[var_name]["units"].append(identity.unit)
            observed_units = variables[var_name]["units"]
            variables[var_name]["unit"] = observed_units[0] if len(observed_units) == 1 else None
            measurement_id = getattr(measurement, "id", None)
            if measurement_id is not None:
                variables[var_name]["measurement_ids"].append(str(measurement_id))
        return variables

    def _find_first_match(
        self,
        variables: Mapping[str, AnalysisVariableState],
        candidates: list[str],
    ) -> AnalysisVariableState | None:
        for name in candidates:
            if name in variables:
                return variables[name]
        return None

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
            parameters=_json_safe(parameters or {}),
            input_query=input_query,
            input_measurement_ids=measurement_ids,
            quality_filter=list(quality_filter) if quality_filter is not None else None,
            selected_variables=_json_safe(selected_variables),
            warnings=warnings,
            status="completed",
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
                scalar_outputs=_json_safe(spec.get("scalar_outputs")),
                series_outputs=_json_safe(spec.get("series_outputs")),
                window_outputs=_json_safe(spec.get("window_outputs")),
                warnings=spec.get("warnings") or [],
            )
            analysis_run.results.append(result)
            db.add(result)

        if commit:
            db.commit()
        return analysis_run


def _required_workspace_id(record: object, label: str) -> UUID:
    """Return a parent-derived workspace or reject an unowned analysis input."""
    workspace_id = getattr(record, "workspace_id", None)
    if workspace_id is None:
        raise AnalysisValidationError(f"Analysis {label} has no workspace owner")
    return UUID(str(workspace_id))


def _json_safe(value: object) -> JsonValue:
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, np.generic):
        return cast(JsonValue, value.item())
    return cast(JsonValue, value)


def _json_object(value: object) -> dict[str, JsonValue]:
    return cast(dict[str, JsonValue], _json_safe(value))
