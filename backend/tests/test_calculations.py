import pytest
import numpy as np
from app.core.calculations import BioprocessCalculator

def test_growth_rate_with_sparse_data():
    """Test growth rate calculation with sparse time points (every 4 hours)"""
    # Sparse time points (every 4 hours) - similar to real bioprocess data
    time = [0, 4, 8, 12, 16, 20]
    biomass = [0.1, 0.4, 1.6, 5.5, 15.9, 47.6]  # Exponential growth pattern
    
    calc = BioprocessCalculator()
    result = calc.calculate_growth_rate(time, biomass)
    
    # Should successfully calculate growth rate
    assert result['growth_rate'] is not None
    assert result['growth_rate'] > 0
    assert result['r_squared'] > 0.9  # Should have good fit
    assert result['doubling_time'] is not None
    assert result['doubling_time'] > 0
    assert result['exponential_phase'][0] is not None
    assert result['exponential_phase'][1] is not None
    
    # Expected growth rate should be around 0.25-0.35 h^-1 for this data
    assert 0.2 < result['growth_rate'] < 0.4

def test_growth_rate_insufficient_data():
    """Test growth rate calculation with insufficient data points"""
    time = [0, 4]  # Only 2 points
    biomass = [0.1, 0.4]
    
    calc = BioprocessCalculator()
    result = calc.calculate_growth_rate(time, biomass)
    
    assert result['growth_rate'] is None
    assert result['r_squared'] is None
    assert result['error'] == 'Insufficient data points'

def test_growth_rate_with_none_values():
    """Test growth rate calculation with None values in data"""
    time = [0, 4, 8, 12, 16, 20]
    biomass = [0.1, None, 1.6, 5.5, None, 47.6]  # Some None values
    
    calc = BioprocessCalculator()
    result = calc.calculate_growth_rate(time, biomass)
    
    # Should handle None values gracefully
    assert result['growth_rate'] is not None or result['error'] is not None

def test_growth_rate_negative_biomass():
    """Test growth rate calculation with negative or zero biomass values"""
    time = [0, 4, 8, 12, 16, 20]
    biomass = [0, 0.4, -1.6, 5.5, 15.9, 47.6]  # Zero and negative values
    
    calc = BioprocessCalculator()
    result = calc.calculate_growth_rate(time, biomass)
    
    # Should filter out invalid biomass values
    assert result['growth_rate'] is not None or result['error'] is not None

def test_yield_calculation_with_different_time_points():
    """Test yield calculation with product and substrate at same sparse intervals"""
    # Product measured every 4 hours
    product_time = [0, 4, 8, 12, 16]
    product = [0, 0.01, 0.02, 0.08, 0.24]
    
    # Substrate measured at same intervals (glucose consumption)
    substrate_time = [0, 4, 8, 12, 16]
    substrate = [13.72, 12.52, 7.43, 0.01, 0.05]  # Decreasing glucose
    
    calc = BioprocessCalculator()
    result = calc.calculate_yield(product, substrate, product_time)
    
    assert result['yield'] is not None
    assert result['substrate_consumed'] > 0
    assert result['product_formed'] > 0
    
    # Algorithm uses initial (min time) and final (max time) values
    # Min time has substrate=13.72, product=0
    # Max time has substrate=0.05, product=0.24  
    # Expected substrate consumed: 13.72 - 0.05 = 13.67
    # Expected product formed: 0.24 - 0 = 0.24
    expected_substrate_consumed = 13.72 - 0.05
    expected_product_formed = 0.24 - 0
    
    assert abs(result['substrate_consumed'] - expected_substrate_consumed) < 0.01
    assert abs(result['product_formed'] - expected_product_formed) < 0.01

def test_yield_calculation_no_substrate_consumption():
    """Test yield calculation when substrate doesn't decrease"""
    product_time = [0, 4, 8, 12]
    product = [0, 0.1, 0.2, 0.3]  # Product increases
    substrate = [10.0, 10.0, 10.0, 10.0]  # Substrate stays constant
    
    calc = BioprocessCalculator()
    result = calc.calculate_yield(product, substrate, product_time)
    
    # Should return yield of 0 when no substrate consumed
    assert result['yield'] == 0
    assert result['substrate_consumed'] == 0

def test_yield_calculation_with_none_values():
    """Test yield calculation with None values"""
    product_time = [0, 4, 8, 12]
    product = [None, 0.1, None, 0.3]
    substrate = [10.0, None, 8.0, 6.0]
    
    calc = BioprocessCalculator()
    result = calc.calculate_yield(product, substrate, product_time)
    
    # Should handle None values by using available data points
    assert result['yield'] is not None or result['error'] is not None

def test_peak_detection_simple_case():
    """Test peak detection with a simple pattern"""
    time = [0, 1, 2, 3, 4, 5, 6, 7, 8]
    values = [1, 2, 5, 3, 1, 4, 7, 2, 1]  # Two clear peaks at indices 2 and 6
    
    calc = BioprocessCalculator()
    result = calc.detect_peaks(time, values)
    
    assert len(result['peak_times']) > 0
    assert len(result['peak_values']) > 0
    assert len(result['peak_indices']) > 0
    
    # Should detect peaks above mean value
    mean_value = np.mean(values)
    for peak_value in result['peak_values']:
        assert peak_value >= mean_value

def test_peak_detection_no_peaks():
    """Test peak detection with monotonic data (no peaks)"""
    time = [0, 1, 2, 3, 4]
    values = [1, 2, 3, 4, 5]  # Monotonically increasing
    
    calc = BioprocessCalculator()
    result = calc.detect_peaks(time, values)
    
    # May or may not find peaks depending on algorithm parameters
    assert isinstance(result['peak_times'], list)
    assert isinstance(result['peak_values'], list)
    assert isinstance(result['peak_indices'], list)

def test_peak_detection_insufficient_data():
    """Test peak detection with insufficient data points"""
    time = [0, 1]
    values = [1, 2]
    
    calc = BioprocessCalculator()
    result = calc.detect_peaks(time, values)
    
    # Should return empty lists for insufficient data
    assert result['peak_times'] == []
    assert result['peak_values'] == []
    assert result['peak_indices'] == []

def test_peak_detection_with_none_values():
    """Test peak detection with None values in data"""
    time = [0, 1, 2, 3, 4, 5]
    values = [1, None, 5, 3, None, 2]
    
    calc = BioprocessCalculator()
    result = calc.detect_peaks(time, values)
    
    # Should handle None values by filtering them out
    assert isinstance(result['peak_times'], list)
    assert isinstance(result['peak_values'], list)
    assert isinstance(result['peak_indices'], list)

def test_bioprocess_calculator_integration():
    """Integration test simulating real bioprocess data"""
    # Simulate 64-hour fermentation with sparse sampling
    time_hours = [0, 4, 8, 12, 16, 20, 24, 28, 32, 36, 40, 44, 48, 52, 56, 60, 64]
    
    # OD 600 data (biomass) - exponential growth then stationary
    od_600 = [0.13, 0.45, 1.54, 5.29, 15.9, 47.6, 95.2, 99.2, 103.2, 107.2, 111.2, 115.2, 119.2, 123.2, 127.2, 131.2, 135.2]
    
    # Product concentration (increasing)
    product = [0, 0.01, 0.02, 0.08, 0.24, 0.75, 1.21, 1.82, 2.55, 3.25, 4.12, 5.05, 6.01, 7.21, 8.46, 9.82, 11.27]
    
    # Glucose concentration (decreasing substrate)
    glucose = [13.72, 12.52, 7.43, 0.01, 0.05, 0.03, 0.04, 0.02, 0.02, 0.02, 0.02, 0.02, 0.02, 0.02, 0.02, 0.02, 0.02]
    
    calc = BioprocessCalculator()
    
    # Test growth rate calculation
    growth_result = calc.calculate_growth_rate(time_hours, od_600)
    assert growth_result['growth_rate'] is not None
    assert growth_result['growth_rate'] > 0
    assert growth_result['doubling_time'] is not None
    
    # Test yield calculation
    yield_result = calc.calculate_yield(product, glucose, time_hours)
    assert yield_result['yield'] is not None
    assert yield_result['substrate_consumed'] > 0
    assert yield_result['product_formed'] > 0
    
    # Test peak detection on OD data
    peaks_result = calc.detect_peaks(time_hours, od_600)
    assert isinstance(peaks_result['peak_times'], list)
    assert isinstance(peaks_result['peak_values'], list)
    assert isinstance(peaks_result['peak_indices'], list)