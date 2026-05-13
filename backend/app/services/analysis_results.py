"""Service boundary for running and persisting analysis results."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import logging
from typing import cast
from uuid import uuid4

import numpy as np
from sqlalchemy.orm import Session

from app.core.calculations import BioprocessCalculator
from app.core.measurement_identity import measurement_metric_identity, split_measurement_type_row
from app.core.quality import quality_matches_filter
from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    Measurement,
    MeasurementType,
    UploadedFile,
)
from app.services.audit_context import AuditContext
from app.services.audit_snapshots import (
    AnalysisResultSpec,
    AnalysisVariableSnapshot,
    AnalysisVariableState,
    JsonValue,
    analysis_variable_snapshot,
)
from app.services.analysis_errors import AnalysisValidationError

METHOD_VERSION = "bioprocess-calculator:v1"
ANALYSIS_TYPE = "growth_yield_peak"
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
    ) -> AnalysisExecution:
        """Run current file-level analyses and persist their reproducible outputs."""
        rows = self._measurement_rows(db, str(file_record.id), quality_filter)
        variables = self._group_measurements_by_variable(rows, quality_filter)
        if not variables:
            raise AnalysisValidationError("No measurement data found for file")

        selected_variables: dict[str, AnalysisVariableSnapshot] = {}
        warnings: list[str] = []
        calculator = BioprocessCalculator()
        analyses: dict[str, JsonValue] = {}
        result_specs: list[AnalysisResultSpec] = []

        biomass_codes = self._variable_codes_by_role(db, "biomass")
        product_codes = self._variable_codes_by_role(db, "product")
        substrate_codes = self._variable_codes_by_role(db, "substrate")
        peak_codes = self._variable_codes_by_role(db, "peak")

        biomass_var = self._find_first_match(variables, biomass_codes)
        if biomass_var:
            growth = _json_object(
                calculator.calculate_growth_rate(
                    biomass_var["times"],
                    biomass_var["values"],
                )
            )
            growth["variable_used"] = biomass_var["display_name"]
            analyses["growth_rate"] = growth
            selected_variables["biomass"] = analysis_variable_snapshot(biomass_var)
            result_specs.append(
                {
                    "result_type": "growth_rate",
                    "measurement_type_id": biomass_var.get("measurement_type_id"),
                    "variable_code": biomass_var["code"],
                    "variable_display_name": biomass_var["display_name"],
                    "scalar_outputs": {
                        key: value
                        for key, value in growth.items()
                        if key not in {"exponential_phase"}
                    },
                    "window_outputs": {"exponential_phase": growth.get("exponential_phase")},
                }
            )
            _append_error_warning(warnings, "growth_rate", growth)

        product_var = self._find_first_match(variables, product_codes)
        substrate_var = self._find_first_match(variables, substrate_codes)
        if product_var and substrate_var:
            yield_result = _json_object(
                calculator.calculate_yield(
                    product_var["values"],
                    substrate_var["values"],
                    product_var["times"],
                )
            )
            yield_result["product_variable"] = product_var["display_name"]
            yield_result["substrate_variable"] = substrate_var["display_name"]
            analyses["yield"] = yield_result
            selected_variables["product"] = analysis_variable_snapshot(product_var)
            selected_variables["substrate"] = analysis_variable_snapshot(substrate_var)
            result_specs.append(
                {
                    "result_type": "yield",
                    "measurement_type_id": product_var.get("measurement_type_id"),
                    "variable_code": product_var["code"],
                    "variable_display_name": product_var["display_name"],
                    "scalar_outputs": yield_result,
                }
            )
            _append_error_warning(warnings, "yield", yield_result)

        peaks_analysis: dict[str, JsonValue] = {}
        for var_name, var_data in variables.items():
            if var_name in peak_codes:
                peaks = _json_object(
                    calculator.detect_peaks(var_data["times"], var_data["values"])
                )
                if peaks["peak_times"]:
                    peaks_analysis[var_data["display_name"]] = peaks
                    result_specs.append(
                        {
                            "result_type": "peaks",
                            "measurement_type_id": var_data.get("measurement_type_id"),
                            "variable_code": var_data["code"],
                            "variable_display_name": var_data["display_name"],
                            "series_outputs": peaks,
                        }
                    )
        if peaks_analysis:
            analyses["peaks"] = peaks_analysis

        legacy_response: dict[str, JsonValue] = {
            "file_id": str(file_record.id),
            "filename": str(file_record.filename),
            "analyses": analyses,
        }
        analysis_run = self._persist(
            db,
            file_record=file_record,
            quality_filter=quality_filter,
            parameters=parameters,
            variables=variables,
            selected_variables=selected_variables,
            warnings=warnings,
            result_specs=result_specs,
            ctx=ctx,
        )
        legacy_response["analysis_run_id"] = str(analysis_run.id)
        return AnalysisExecution(
            analysis_run=analysis_run,
            legacy_response=legacy_response,
        )

    def _measurement_rows(
        self,
        db: Session,
        file_id: str,
        quality_filter: tuple[str, ...] | None,
    ) -> Sequence[object]:
        filters = [Measurement.file_id == file_id]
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
                    "measurement_type_id": getattr(metric, "id", None),
                    "run_id": getattr(measurement, "run_id", None),
                }
            variables[var_name]["times"].append(measurement.time_hours)
            variables[var_name]["values"].append(measurement.value_numeric)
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
        file_record: UploadedFile,
        quality_filter: tuple[str, ...] | None,
        parameters: Mapping[str, JsonValue] | None,
        variables: Mapping[str, AnalysisVariableState],
        selected_variables: Mapping[str, AnalysisVariableSnapshot],
        warnings: list[str],
        result_specs: list[AnalysisResultSpec],
        ctx: AuditContext,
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
        analysis_run = AnalysisRun(
            id=uuid4(),
            uploaded_file_id=file_record.id,
            run_id=run_ids[0] if run_ids else None,
            analysis_type=ANALYSIS_TYPE,
            method_version=METHOD_VERSION,
            parameters=_json_safe(parameters or {}),
            input_query={
                "file_id": str(file_record.id),
                "source": "uploaded_file",
            },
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

        db.commit()
        return analysis_run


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


def _append_error_warning(
    warnings: list[str],
    result_type: str,
    result: Mapping[str, JsonValue],
) -> None:
    error = result.get("error")
    if error:
        warnings.append(f"{result_type}: {error}")
