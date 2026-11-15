"""Analysis method classes for reproducible bioprocess calculations."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from uuid import UUID

from app.core.calculations import BioprocessCalculator
from app.schemas.scientific_specs import (
    IntervalWindow,
    RateCalculation,
    RateParameters,
    ScientificSpecV1,
    SpecInput,
    SpecOutput,
    SpecSelection,
)
from app.services.audit_snapshots import (
    AnalysisResultSpec,
    AnalysisVariableSnapshot,
    AnalysisVariableState,
    AnalysisWarning,
    AnalysisWarningCode,
    JsonValue,
    analysis_variable_snapshot,
    analysis_warning_snapshot,
    json_object,
)
from app.services.scientific_methods import (
    Observation,
    ResolvedAcquisition,
    RateScalarResult,
    RunEvaluationInput,
    evaluate,
)

WINDOW_STRATEGY = "shortest_fitted_doubling"


@dataclass
class AnalysisMethodResult:
    """Computed payloads and diagnostics from one analysis method."""

    selected_variables: dict[str, AnalysisVariableSnapshot] = field(default_factory=dict)
    result_specs: list[AnalysisResultSpec] = field(default_factory=list)
    warnings: list[AnalysisWarning] = field(default_factory=list)


def _warning(
    code: AnalysisWarningCode,
    message: str,
    **detail: JsonValue,
) -> AnalysisWarning:
    return analysis_warning_snapshot(code=code, message=message, detail=detail)


def _missing_role(role: str) -> AnalysisWarning:
    return _warning(
        AnalysisWarningCode.MISSING_ROLE,
        f"No active measurement type with analysis role '{role}' was available.",
        role=role,
    )


def _low_quality_warnings(
    role: str,
    variable: AnalysisVariableState,
) -> list[AnalysisWarning]:
    low_qualities = sorted({quality for quality in variable["qualities"] if quality != "good"})
    if not low_qualities:
        return []
    return [
        _warning(
            AnalysisWarningCode.LOW_QUALITY_DATA,
            f"{role} analysis used non-good quality measurements.",
            role=role,
            variable_code=variable["code"],
            qualities=low_qualities,
        )
    ]


def _mixed_unit_warnings(
    *,
    result_type: str,
    role: str,
    variable: AnalysisVariableState,
) -> list[AnalysisWarning]:
    units = sorted(set(variable["units"]))
    if len(units) <= 1:
        return []
    return [
        _warning(
            AnalysisWarningCode.UNIT_MISMATCH,
            f"{result_type} used a {role} series with mixed units.",
            result_type=result_type,
            role=role,
            variable_code=variable["code"],
            units=units,
        )
    ]


def _sparse_warning(
    *,
    result_type: str,
    variable: AnalysisVariableState,
    minimum_points: int,
) -> AnalysisWarning | None:
    points = len(variable["values"])
    if points >= minimum_points:
        return None
    return _warning(
        AnalysisWarningCode.SPARSE_DATA,
        f"{result_type} has too few points for a robust calculation.",
        result_type=result_type,
        variable_code=variable["code"],
        points=points,
        minimum_points=minimum_points,
    )


def _error_warning(
    result_type: str,
    result: dict[str, JsonValue],
) -> AnalysisWarning | None:
    error = result.get("error")
    if not isinstance(error, str) or not error:
        return None
    error_code = result.get("error_code")
    code = (
        AnalysisWarningCode.NON_POSITIVE_SUBSTRATE_CONSUMPTION
        if error_code == AnalysisWarningCode.NON_POSITIVE_SUBSTRATE_CONSUMPTION
        else AnalysisWarningCode.SPARSE_DATA
    )
    message = (
        "Yield requires positive substrate consumption."
        if code == AnalysisWarningCode.NON_POSITIVE_SUBSTRATE_CONSUMPTION
        else f"{result_type} calculation returned a sparse-data diagnostic."
    )
    return _warning(code, message, result_type=result_type, error=error)


def _qualifier_warnings(
    *,
    result_type: str,
    product: AnalysisVariableState,
    substrate: AnalysisVariableState,
) -> list[AnalysisWarning]:
    warnings: list[AnalysisWarning] = []
    if product["unit"] and substrate["unit"] and product["unit"] != substrate["unit"]:
        warnings.append(
            _warning(
                AnalysisWarningCode.UNIT_MISMATCH,
                f"{result_type} used product and substrate measurements with different units.",
                result_type=result_type,
                product_unit=product["unit"],
                substrate_unit=substrate["unit"],
            )
        )
    if product["basis"] and substrate["basis"] and product["basis"] != substrate["basis"]:
        warnings.append(
            _warning(
                AnalysisWarningCode.BASIS_MISMATCH,
                f"{result_type} used product and substrate measurements with different bases.",
                result_type=result_type,
                product_basis=product["basis"],
                substrate_basis=substrate["basis"],
            )
        )
    if product["method"] and substrate["method"] and product["method"] != substrate["method"]:
        warnings.append(
            _warning(
                AnalysisWarningCode.METHOD_MISMATCH,
                f"{result_type} used product and substrate measurements from different methods.",
                result_type=result_type,
                product_method=product["method"],
                substrate_method=substrate["method"],
            )
        )
    if not product["basis"] or not substrate["basis"]:
        warnings.append(
            _warning(
                AnalysisWarningCode.MISSING_CONTEXT,
                f"{result_type} basis metadata is incomplete.",
                result_type=result_type,
                product_basis=product["basis"],
                substrate_basis=substrate["basis"],
            )
        )
    return warnings


# `evaluate` checks these identities only against each other. The role's series is
# already one acquisition of one metric, and analysis roles carry no catalogue unit.
_SERIES = UUID(int=0)
_SERIES_BASIS = SpecOutput(unit_id=_SERIES)


def _rate_v1_over_window(
    variable: AnalysisVariableState, start_hours: float, end_hours: float
) -> RateScalarResult:
    """Evaluate ``rate:v1`` log-linear over a closed interval of the role's series."""
    spec = ScientificSpecV1(
        input=SpecInput(metric_id=_SERIES, source_kind="measurements"),
        selection=SpecSelection(
            window=IntervalWindow(kind="interval", start_hours=start_hours, end_hours=end_hours)
        ),
        calculation=RateCalculation(
            method="rate:v1",
            parameters=RateParameters(fit="log_linear", input_basis=_SERIES_BASIS),
        ),
        output=_SERIES_BASIS,
    )
    result = evaluate(
        spec,
        RunEvaluationInput(
            run_id=_SERIES,
            acquisition=ResolvedAcquisition(_SERIES),
            values_unit_id=_SERIES,
            observations=(
                Observation(
                    origin_id=str(index),
                    acquisition_id=_SERIES,
                    quality="good",
                    value=value,
                    time_hours=time,
                )
                for index, (time, value) in enumerate(
                    zip(variable["times"], variable["values"], strict=True)
                )
            ),
        ),
    )
    assert isinstance(result, RateScalarResult), "rate:v1 returns fit evidence"
    return result


class GrowthMethod:
    """Specific growth-rate analysis."""

    def __init__(self, calculator: BioprocessCalculator):
        self.calculator = calculator

    def run(self, variables: dict[str, AnalysisVariableState]) -> AnalysisMethodResult:
        """Report the ``rate:v1`` growth rate over the chosen exponential window."""
        biomass = variables.get("biomass")
        if biomass is None:
            return AnalysisMethodResult(warnings=[_missing_role("biomass")])

        window = self.calculator.growth_window(biomass["times"], biomass["values"])
        diagnostics: dict[str, JsonValue] = {
            "window_strategy": WINDOW_STRATEGY,
            "search_nonpositive_excluded": window.nonpositive_excluded,
        }
        growth_rate = r_squared = None
        if window.start_hours is not None and window.end_hours is not None:
            rate = _rate_v1_over_window(biomass, window.start_hours, window.end_hours)
            growth_rate = rate.value
            r_squared = rate.fit.r_squared
            diagnostics["rate"] = {
                "method": rate.method,
                "fit": "log_linear",
                "evaluator_version": rate.evaluator_version,
                "outcome": rate.outcome.value,
                "reason": rate.reason.value if rate.reason else None,
                "n": rate.fit.n,
                "accounting": json_object(asdict(rate.accounting)),
            }
        warnings = [
            *_low_quality_warnings("biomass", biomass),
            *_mixed_unit_warnings(
                result_type="growth_rate",
                role="biomass",
                variable=biomass,
            ),
        ]
        sparse = _sparse_warning(result_type="growth_rate", variable=biomass, minimum_points=3)
        if sparse is not None:
            warnings.append(sparse)
        if growth_rate is None:
            warnings.append(
                _warning(
                    AnalysisWarningCode.NO_EXPONENTIAL_WINDOW,
                    "No log-linear window in which biomass doubled.",
                    result_type="growth_rate",
                    variable_code=biomass["code"],
                    nonpositive_excluded=window.nonpositive_excluded,
                )
            )
        return AnalysisMethodResult(
            selected_variables={"biomass": analysis_variable_snapshot(biomass)},
            result_specs=[
                {
                    "result_type": "growth_rate",
                    "measurement_type_id": biomass.get("measurement_type_id"),
                    "variable_code": biomass["code"],
                    "variable_display_name": biomass["display_name"],
                    "scalar_outputs": {
                        "growth_rate": growth_rate,
                        "r_squared": r_squared,
                        "doubling_time": math.log(2) / growth_rate if growth_rate else None,
                        "variable_used": biomass["display_name"],
                    },
                    "window_outputs": {
                        "exponential_phase": [window.start_hours, window.end_hours],
                        "diagnostics": diagnostics,
                    },
                    "warnings": warnings,
                }
            ],
            warnings=warnings,
        )


class YieldMethod:
    """Product/substrate yield analysis."""

    def __init__(self, calculator: BioprocessCalculator):
        self.calculator = calculator

    def run(self, variables: dict[str, AnalysisVariableState]) -> AnalysisMethodResult:
        """Calculate product/substrate yield and compatibility diagnostics."""
        product = variables.get("product")
        substrate = variables.get("substrate")
        warnings: list[AnalysisWarning] = []
        if product is None:
            warnings.append(_missing_role("product"))
        if substrate is None:
            warnings.append(_missing_role("substrate"))
        if product is None or substrate is None:
            return AnalysisMethodResult(warnings=warnings)

        yield_result = json_object(
            self.calculator.calculate_yield(
                product["values"],
                product["times"],
                substrate["values"],
                substrate["times"],
            )
        )
        yield_result["product_variable"] = product["display_name"]
        yield_result["substrate_variable"] = substrate["display_name"]
        warnings.extend(_low_quality_warnings("product", product))
        warnings.extend(_low_quality_warnings("substrate", substrate))
        warnings.extend(
            _mixed_unit_warnings(result_type="yield", role="product", variable=product)
        )
        warnings.extend(
            _mixed_unit_warnings(result_type="yield", role="substrate", variable=substrate)
        )
        warnings.extend(
            _qualifier_warnings(
                result_type="yield",
                product=product,
                substrate=substrate,
            )
        )
        error_warning = _error_warning("yield", yield_result)
        if error_warning is not None:
            warnings.append(error_warning)
        return AnalysisMethodResult(
            selected_variables={
                "product": analysis_variable_snapshot(product),
                "substrate": analysis_variable_snapshot(substrate),
            },
            result_specs=[
                {
                    "result_type": "yield",
                    "measurement_type_id": product.get("measurement_type_id"),
                    "variable_code": product["code"],
                    "variable_display_name": product["display_name"],
                    "scalar_outputs": yield_result,
                    "warnings": warnings,
                }
            ],
            warnings=warnings,
        )


class ProductivityMethod:
    """Productivity analysis over observed product endpoints."""

    def __init__(self, calculator: BioprocessCalculator):
        self.calculator = calculator

    def run(self, variables: dict[str, AnalysisVariableState]) -> AnalysisMethodResult:
        """Calculate average product formation rate."""
        product = variables.get("product")
        if product is None:
            return AnalysisMethodResult(warnings=[_missing_role("product")])

        productivity = json_object(
            self.calculator.calculate_productivity(product["values"], product["times"])
        )
        productivity["product_variable"] = product["display_name"]
        warnings = [
            *_low_quality_warnings("product", product),
            *_mixed_unit_warnings(
                result_type="productivity",
                role="product",
                variable=product,
            ),
            _warning(
                AnalysisWarningCode.MISSING_CONTEXT,
                "Productivity was calculated over observed endpoints without "
                "feed or phase context.",
                result_type="productivity",
                variable_code=product["code"],
            ),
        ]
        error_warning = _error_warning("productivity", productivity)
        if error_warning is not None:
            warnings.append(error_warning)
        return AnalysisMethodResult(
            selected_variables={"product": analysis_variable_snapshot(product)},
            result_specs=[
                {
                    "result_type": "productivity",
                    "measurement_type_id": product.get("measurement_type_id"),
                    "variable_code": product["code"],
                    "variable_display_name": product["display_name"],
                    "scalar_outputs": productivity,
                    "warnings": warnings,
                }
            ],
            warnings=warnings,
        )


class PeakMethod:
    """Peak detection for configured peak-role variables."""

    def __init__(self, calculator: BioprocessCalculator):
        self.calculator = calculator

    def run(self, variables: dict[str, AnalysisVariableState]) -> AnalysisMethodResult:
        """Detect peaks for the configured peak-role variable."""
        peak = variables.get("peak")
        if peak is None:
            return AnalysisMethodResult(warnings=[_missing_role("peak")])

        specs: list[AnalysisResultSpec] = []
        warnings: list[AnalysisWarning] = []
        peaks = json_object(self.calculator.detect_peaks(peak["times"], peak["values"]))
        warnings.extend(_low_quality_warnings("peak", peak))
        warnings.extend(_mixed_unit_warnings(result_type="peaks", role="peak", variable=peak))
        sparse_warning = _sparse_warning(
            result_type="peaks",
            variable=peak,
            minimum_points=3,
        )
        if sparse_warning is not None:
            warnings.append(sparse_warning)
        if peaks["peak_times"]:
            specs.append(
                {
                    "result_type": "peaks",
                    "measurement_type_id": peak.get("measurement_type_id"),
                    "variable_code": peak["code"],
                    "variable_display_name": peak["display_name"],
                    "series_outputs": peaks,
                    "warnings": warnings,
                }
            )

        return AnalysisMethodResult(
            result_specs=specs,
            warnings=warnings,
        )
