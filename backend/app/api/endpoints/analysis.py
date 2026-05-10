"""Endpoints for analysis routines on uploaded bioprocess data."""

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.core.auth import require_auth
from app.core.calculations import BioprocessCalculator
from app.core.quality import parse_quality_filter, quality_matches_filter
from app.core.rate_limit import QUERY_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import Measurement, MeasurementType, UploadedFile
from app.schemas.auth import Principal

router = APIRouter()


def _split_measurement_row(row):
    """Return a Measurement and optional joined MeasurementType from a query row."""
    if isinstance(row, Measurement):
        return row, None
    try:
        measurement, measurement_type = row
    except (TypeError, ValueError):
        return row, None
    return measurement, measurement_type


def _get_variable_codes_by_role(db: Session, role: str) -> list[str]:
    """Get variable codes for an analysis role from database.

    Args:
        db: Database session.
        role: Analysis role ('biomass', 'product', 'substrate', 'peak').

    Returns:
        List of measurement type codes with the specified analysis role.
    """
    # TODO: Implement priority-based selection instead of first-match semantics
    # When multiple variables exist, should select based on data quality/quantity
    types = db.query(MeasurementType).filter(
        MeasurementType.analysis_role == role,
        MeasurementType.is_active == True  # noqa: E712
    ).order_by(MeasurementType.name).all()
    return [t.code for t in types]


def _group_measurements_by_variable(
    rows: list,
    allowed_qualities: tuple[str, ...] | None = None,
) -> dict:
    """Group measurement rows by variable name into time/value series."""
    # TODO: Add data validation before analysis
    # Verify minimum data points, check for NaN/outliers, validate time ranges
    variables = {}
    for row in rows:
        measurement, measurement_type = _split_measurement_row(row)
        if not quality_matches_filter(
            getattr(measurement, "quality", "good"),
            allowed_qualities,
        ):
            continue
        if measurement.time_hours is None or measurement.value_numeric is None:
            continue
        meta = measurement.measurement_metadata or {}
        var_name = measurement_type.code if measurement_type is not None else None
        if not var_name:
            var_name = meta.get('variable_name')
        if not var_name:
            continue
        if var_name not in variables:
            variables[var_name] = {
                'times': [],
                'values': [],
                'display_name': (
                    meta.get('variable_display_name')
                    or (measurement_type.name if measurement_type is not None else None)
                    or var_name
                ),
                'unit': meta.get('unit_symbol')
            }
        variables[var_name]['times'].append(measurement.time_hours)
        variables[var_name]['values'].append(measurement.value_numeric)
    return variables


def _find_first_match(variables: dict, candidates: list) -> dict | None:
    """Return first variable matching any candidate name."""
    for name in candidates:
        if name in variables:
            return variables[name]
    return None


@router.post("/analyze/{file_id}")
@limiter.limit(QUERY_LIMIT)
async def analyze_data(
    request: Request,
    file_id: str,
    quality: str | None = Query(None, description="Comma-separated quality values."),
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Run growth, yield, and peak analyses for an uploaded file."""
    file_record = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
    if not file_record:
        raise HTTPException(404, "File not found")

    try:
        allowed_qualities = parse_quality_filter(quality)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    filters = [Measurement.file_id == file_id]
    if allowed_qualities is not None:
        filters.append(Measurement.quality.in_(allowed_qualities))

    rows = (
        db.query(Measurement, MeasurementType)
        .outerjoin(MeasurementType, Measurement.measurement_type_id == MeasurementType.id)
        .filter(*filters)
        .order_by(Measurement.time_hours)
        .all()
    )

    variables = _group_measurements_by_variable(rows, allowed_qualities)
    if not variables:
        raise HTTPException(404, "No measurement data found for file")

    # Get variable codes by analysis role from database
    biomass_codes = _get_variable_codes_by_role(db, 'biomass')
    product_codes = _get_variable_codes_by_role(db, 'product')
    substrate_codes = _get_variable_codes_by_role(db, 'substrate')
    peak_codes = _get_variable_codes_by_role(db, 'peak')

    calculator = BioprocessCalculator()
    results = {
        'file_id': file_id,
        'filename': file_record.filename,
        'analyses': {}
    }

    biomass_var = _find_first_match(variables, biomass_codes)
    if biomass_var:
        growth_analysis = calculator.calculate_growth_rate(
            biomass_var['times'],
            biomass_var['values']
        )
        results['analyses']['growth_rate'] = {
            **growth_analysis,
            'variable_used': biomass_var['display_name']
        }

    product_var = _find_first_match(variables, product_codes)
    substrate_var = _find_first_match(variables, substrate_codes)

    if product_var and substrate_var:
        yield_analysis = calculator.calculate_yield(
            product_var['values'],
            substrate_var['values'],
            product_var['times']
        )
        results['analyses']['yield'] = {
            **yield_analysis,
            'product_variable': product_var['display_name'],
            'substrate_variable': substrate_var['display_name']
        }

    peaks_analysis = {}
    for var_name, var_data in variables.items():
        if var_name in peak_codes:
            peaks = calculator.detect_peaks(var_data['times'], var_data['values'])
            if peaks['peak_times']:
                peaks_analysis[var_data['display_name']] = peaks

    if peaks_analysis:
        results['analyses']['peaks'] = peaks_analysis

    return results
