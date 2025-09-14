"""Endpoints for analysis routines on uploaded bioprocess data."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.db.database import get_db
from app.models.domain import Measurement, UploadedFile
from app.core.calculations import BioprocessCalculator
from typing import Dict, List
from datetime import timezone

router = APIRouter()

@router.post("/analyze/{file_id}")
async def analyze_data(
    file_id: str,
    db: Session = Depends(get_db)
):
    """Run growth, yield, and peak analyses for a given upload.

    Args:
        file_id: The uploaded file identifier.
        db: SQLAlchemy session dependency.

    Returns:
        JSON object with keys:
        - file_id, filename
        - analyses: Contains optional results for growth_rate, yield, and peaks
          depending on available variables. Growth prefers variables in order
          ['od_600', 'dry_cell_weight', 'biomass'].

    Raises:
        HTTPException: 404 if file not found or no measurement data is present.
    """
    # Check file exists
    file_record = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
    if not file_record:
        raise HTTPException(404, "File not found")
    
    # Prefer new combined measurements for analysis; fallback to legacy
    new_rows = db.query(Measurement).filter(
        Measurement.file_id == file_id
    ).order_by(Measurement.time_hours).all()

    variables = {}
    if new_rows:
        for r in new_rows:
            if r.time_hours is None or r.value_numeric is None:
                continue
            var_name = r.measurement_metadata.get('variable_name') if r.measurement_metadata else None
            disp_name = r.measurement_metadata.get('variable_display_name') if r.measurement_metadata else (var_name or '')
            unit_symbol = r.measurement_metadata.get('unit_symbol') if r.measurement_metadata else None
            if not var_name:
                continue
            if var_name not in variables:
                variables[var_name] = {
                    'times': [],
                    'values': [],
                    'display_name': disp_name,
                    'unit': unit_symbol
                }
            variables[var_name]['times'].append(r.time_hours)
            variables[var_name]['values'].append(r.value_numeric)
    
    if not variables:
        raise HTTPException(404, "No measurement data found for file")
    
    calculator = BioprocessCalculator()
    results = {
        'file_id': file_id,
        'filename': file_record.filename,
        'analyses': {}
    }
    
    # Growth rate calculation (using OD or biomass data)
    biomass_var = None
    for var_name in ['od_600', 'dry_cell_weight', 'biomass']:
        if var_name in variables:
            biomass_var = variables[var_name]
            break
    
    if biomass_var:
        growth_analysis = calculator.calculate_growth_rate(
            biomass_var['times'],
            biomass_var['values']
        )
        results['analyses']['growth_rate'] = {
            **growth_analysis,
            'variable_used': biomass_var['display_name']
        }
    
    # Yield calculation
    product_var = None
    substrate_var = None
    
    for var_name in ['product_kg', 'product_concentration']:
        if var_name in variables:
            product_var = variables[var_name]
            break
    
    for var_name in ['glucose', 'glucose_g_l']:
        if var_name in variables:
            substrate_var = variables[var_name]
            break
    
    if product_var and substrate_var:
        # Find common time points or interpolate
        yield_analysis = calculator.calculate_yield(
            product_var['values'],
            substrate_var['values'],
            product_var['times']  # Assuming same time points for now
        )
        results['analyses']['yield'] = {
            **yield_analysis,
            'product_variable': product_var['display_name'],
            'substrate_variable': substrate_var['display_name']
        }
    
    # Peak detection for key variables
    peaks_analysis = {}
    for var_name, var_data in variables.items():
        if var_name in ['od_600', 'do', 'cer', 'product_concentration']:
            peaks = calculator.detect_peaks(var_data['times'], var_data['values'])
            if peaks['peak_times']:
                peaks_analysis[var_data['display_name']] = peaks
    
    if peaks_analysis:
        results['analyses']['peaks'] = peaks_analysis
    
    return results
