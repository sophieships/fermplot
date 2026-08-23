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
    assert result["growth_rate"] is not None
    assert result["growth_rate"] > 0
    assert result["r_squared"] > 0.9  # Should have good fit
    assert result["doubling_time"] is not None
    assert result["doubling_time"] > 0
    assert result["exponential_phase"][0] is not None
    assert result["exponential_phase"][1] is not None

    # Expected growth rate should be around 0.25-0.35 h^-1 for this data
    assert 0.2 < result["growth_rate"] < 0.4


def test_growth_rate_insufficient_data():
    """Test growth rate calculation with insufficient data points"""
    time = [0, 4]  # Only 2 points
    biomass = [0.1, 0.4]

    calc = BioprocessCalculator()
    result = calc.calculate_growth_rate(time, biomass)

    assert result["growth_rate"] is None
    assert result["r_squared"] is None
    assert result["error"] == "Insufficient data points"


def test_growth_rate_with_none_values():
    """Test growth rate calculation with None values in data"""
    time = [0, 4, 8, 12, 16, 20]
    biomass = [0.1, None, 1.6, 5.5, None, 47.6]  # Some None values

    calc = BioprocessCalculator()
    result = calc.calculate_growth_rate(time, biomass)

    # Should handle None values gracefully
    assert result["growth_rate"] is not None or result["error"] is not None


def test_growth_rate_negative_biomass():
    """Test growth rate calculation with negative or zero biomass values"""
    time = [0, 4, 8, 12, 16, 20]
    biomass = [0, 0.4, -1.6, 5.5, 15.9, 47.6]  # Zero and negative values

    calc = BioprocessCalculator()
    result = calc.calculate_growth_rate(time, biomass)

    # Should filter out invalid biomass values
    assert result["growth_rate"] is not None or result["error"] is not None


def test_yield_calculation_with_different_time_points():
    """Test yield calculation with product and substrate at same sparse intervals"""
    # Product measured every 4 hours
    product_time = [0, 4, 8, 12, 16]
    product = [0, 0.01, 0.02, 0.08, 0.24]

    # Substrate measured at same intervals (glucose consumption)
    substrate = [13.72, 12.52, 7.43, 0.01, 0.05]  # Decreasing glucose

    calc = BioprocessCalculator()
    result = calc.calculate_yield(product, substrate, product_time)

    assert result["yield"] is not None
    assert result["substrate_consumed"] > 0
    assert result["product_formed"] > 0

    # Algorithm uses initial (min time) and final (max time) values
    # Min time has substrate=13.72, product=0
    # Max time has substrate=0.05, product=0.24
    # Expected substrate consumed: 13.72 - 0.05 = 13.67
    # Expected product formed: 0.24 - 0 = 0.24
    expected_substrate_consumed = 13.72 - 0.05
    expected_product_formed = 0.24 - 0

    assert abs(result["substrate_consumed"] - expected_substrate_consumed) < 0.01
    assert abs(result["product_formed"] - expected_product_formed) < 0.01


def test_yield_calculation_reports_zero_substrate_consumption():
    """A flat substrate series should produce a diagnostic, not a numeric zero."""
    product_time = [0, 4, 8, 12]
    product = [0, 0.1, 0.2, 0.3]  # Product increases
    substrate = [10.0, 10.0, 10.0, 10.0]  # Substrate stays constant

    calc = BioprocessCalculator()
    result = calc.calculate_yield(product, substrate, product_time)

    assert result["yield"] is None
    assert result["substrate_consumed"] == 0
    assert result["error_code"] == "non_positive_substrate_consumption"
    assert result["error"] == "Substrate consumption must be positive"


def test_yield_calculation_reports_negative_substrate_consumption():
    """A rising substrate series should preserve its negative diagnostic context."""
    calc = BioprocessCalculator()
    result = calc.calculate_yield(
        product=[0.0, 0.3],
        substrate=[10.0, 12.0],
        time=[0.0, 4.0],
    )

    assert result["yield"] is None
    assert result["substrate_consumed"] == -2.0
    assert result["error_code"] == "non_positive_substrate_consumption"
    assert result["error"] == "Substrate consumption must be positive"


def test_yield_calculation_with_none_values():
    """Test yield calculation with None values"""
    product_time = [0, 4, 8, 12]
    product = [None, 0.1, None, 0.3]
    substrate = [10.0, None, 8.0, 6.0]

    calc = BioprocessCalculator()
    result = calc.calculate_yield(product, substrate, product_time)

    # Should handle None values by using available data points
    assert result["yield"] is not None or result["error"] is not None


def test_productivity_calculation_with_sparse_product_data():
    """Test productivity calculation over observed sparse endpoints."""
    time = [0, 8, 16]
    product = [0.0, 1.2, 3.2]

    calc = BioprocessCalculator()
    result = calc.calculate_productivity(product, time)

    assert result["productivity"] == 0.2
    assert result["product_formed"] == 3.2
    assert result["elapsed_time_hours"] == 16


def test_productivity_calculation_requires_two_points():
    """Test productivity diagnostic for insufficient product data."""
    calc = BioprocessCalculator()
    result = calc.calculate_productivity([1.0], [0])

    assert result["productivity"] is None
    assert result["error"] == "Insufficient product data points"


def test_peak_detection_simple_case():
    """Test peak detection with a simple pattern"""
    time = [0, 1, 2, 3, 4, 5, 6, 7, 8]
    values = [1, 2, 5, 3, 1, 4, 7, 2, 1]  # Two clear peaks at indices 2 and 6

    calc = BioprocessCalculator()
    result = calc.detect_peaks(time, values)

    assert len(result["peak_times"]) > 0
    assert len(result["peak_values"]) > 0
    assert len(result["peak_indices"]) > 0

    # Should detect peaks above mean value
    mean_value = np.mean(values)
    for peak_value in result["peak_values"]:
        assert peak_value >= mean_value


def test_peak_detection_no_peaks():
    """Test peak detection with monotonic data (no peaks)"""
    time = [0, 1, 2, 3, 4]
    values = [1, 2, 3, 4, 5]  # Monotonically increasing

    calc = BioprocessCalculator()
    result = calc.detect_peaks(time, values)

    # May or may not find peaks depending on algorithm parameters
    assert isinstance(result["peak_times"], list)
    assert isinstance(result["peak_values"], list)
    assert isinstance(result["peak_indices"], list)


def test_peak_detection_insufficient_data():
    """Test peak detection with insufficient data points"""
    time = [0, 1]
    values = [1, 2]

    calc = BioprocessCalculator()
    result = calc.detect_peaks(time, values)

    # Should return empty lists for insufficient data
    assert result["peak_times"] == []
    assert result["peak_values"] == []
    assert result["peak_indices"] == []


def test_peak_detection_with_none_values():
    """Test peak detection with None values in data"""
    time = [0, 1, 2, 3, 4, 5]
    values = [1, None, 5, 3, None, 2]

    calc = BioprocessCalculator()
    result = calc.detect_peaks(time, values)

    # Should handle None values by filtering them out
    assert isinstance(result["peak_times"], list)
    assert isinstance(result["peak_values"], list)
    assert isinstance(result["peak_indices"], list)


def test_bioprocess_calculator_integration():
    """Integration test simulating real bioprocess data"""
    # Simulate 64-hour fermentation with sparse sampling
    time_hours = [0, 4, 8, 12, 16, 20, 24, 28, 32, 36, 40, 44, 48, 52, 56, 60, 64]

    # OD 600 data (biomass) - exponential growth then stationary
    od_600 = [
        0.13,
        0.45,
        1.54,
        5.29,
        15.9,
        47.6,
        95.2,
        99.2,
        103.2,
        107.2,
        111.2,
        115.2,
        119.2,
        123.2,
        127.2,
        131.2,
        135.2,
    ]

    # Product concentration (increasing)
    product = [
        0,
        0.01,
        0.02,
        0.08,
        0.24,
        0.75,
        1.21,
        1.82,
        2.55,
        3.25,
        4.12,
        5.05,
        6.01,
        7.21,
        8.46,
        9.82,
        11.27,
    ]

    # Glucose concentration (decreasing substrate)
    glucose = [
        13.72,
        12.52,
        7.43,
        0.01,
        0.05,
        0.03,
        0.04,
        0.02,
        0.02,
        0.02,
        0.02,
        0.02,
        0.02,
        0.02,
        0.02,
        0.02,
        0.02,
    ]

    calc = BioprocessCalculator()

    # Test growth rate calculation
    growth_result = calc.calculate_growth_rate(time_hours, od_600)
    assert growth_result["growth_rate"] is not None
    assert growth_result["growth_rate"] > 0
    assert growth_result["doubling_time"] is not None

    # Test yield calculation
    yield_result = calc.calculate_yield(product, glucose, time_hours)
    assert yield_result["yield"] is not None
    assert yield_result["substrate_consumed"] > 0
    assert yield_result["product_formed"] > 0

    # Test peak detection on OD data
    peaks_result = calc.detect_peaks(time_hours, od_600)
    assert isinstance(peaks_result["peak_times"], list)
    assert isinstance(peaks_result["peak_values"], list)


def test_growth_rate_synthetic_data_01_case():
    """Test growth rate detection with synthetic_data_01.csv pattern.

    This test reproduces the issue where the algorithm incorrectly
    selected the stationary phase (48-64h) instead of exponential (0-16h).
    """
    # Data from synthetic_data_01.csv (OD 600 measurements)
    time = [
        0.0,
        4.0,
        8.0,
        12.0,
        16.0,
        20.0,
        24.0,
        28.0,
        32.0,
        36.0,
        40.0,
        44.0,
        48.0,
        52.0,
        56.0,
        60.0,
        64.0,
    ]
    biomass = [
        0.13,
        0.45,
        1.54,
        5.29,
        15.9,
        47.6,
        95.2,
        99.2,
        103.2,
        107.2,
        111.2,
        115.2,
        119.2,
        123.2,
        127.2,
        131.2,
        135.2,
    ]

    calc = BioprocessCalculator()
    result = calc.calculate_growth_rate(time, biomass)

    # Should correctly identify early exponential phase, not stationary phase
    assert result["growth_rate"] is not None
    assert result["exponential_phase"][0] < 20.0  # Should start before 20h
    assert result["growth_rate"] > 0.25  # Should be a significant growth rate
    assert result["doubling_time"] < 5.0  # Should have reasonable doubling time


def test_growth_rate_with_high_r2_stationary_phase():
    """Test that algorithm avoids selecting stationary phase with high R².

    Creates data where stationary phase has higher R² than exponential phase,
    but growth rate is below the minimum threshold.
    """
    # Exponential phase (0-12h) with some noise
    exp_time = [0, 4, 8, 12]
    exp_biomass = [0.1, 0.38, 1.47, 5.12]  # ~0.3 h^-1 growth with slight noise

    # Stationary phase (16-40h) with very linear but slow growth
    stat_time = [16, 20, 24, 28, 32, 36, 40]
    stat_biomass = [100.0, 100.5, 101.0, 101.5, 102.0, 102.5, 103.0]  # Very linear, ~0.002 h^-1

    time = exp_time + stat_time
    biomass = exp_biomass + stat_biomass

    calc = BioprocessCalculator()
    result = calc.calculate_growth_rate(time, biomass)

    # Should select exponential phase despite potentially lower R²
    assert result["growth_rate"] is not None
    assert result["exponential_phase"][0] < 16.0  # Should be in exponential phase
    assert result["growth_rate"] > 0.05  # Should be above minimum threshold


def test_growth_rate_similar_r2_prefer_earlier():
    """Test that algorithm prioritizes maximum growth rate over R² optimization.

    The algorithm now correctly selects the 0-16h window since the 12-28h window's
    growth rate falls outside the 30% tolerance (only 30% of max) despite having
    better R². This ensures biological relevance in exponential phase detection.
    """
    # Two exponential phases with similar R² but different timing
    # Early phase: 0-12h
    early_time = [0, 4, 8, 12]
    early_biomass = [0.1, 0.4, 1.6, 6.4]  # Good exponential growth

    # Late phase: 16-28h (also exponential but should be deprioritized)
    late_time = [16, 20, 24, 28]
    late_biomass = [10.0, 14.0, 19.6, 27.4]  # Similar growth pattern

    # Transition phase
    transition_time = [32, 36, 40]
    transition_biomass = [30.0, 31.0, 32.0]  # Slower growth

    time = early_time + late_time + transition_time
    biomass = early_biomass + late_biomass + transition_biomass

    calc = BioprocessCalculator()
    result = calc.calculate_growth_rate(time, biomass)

    # Should prefer window with maximum growth rate (0-16h)
    # The 12-28h window is rejected due to growth rate ratio enforcement
    assert result["growth_rate"] is not None
    assert result["exponential_phase"][0] <= 4.0  # Should start in early phase
    assert result["growth_rate"] > 0.25  # Should be high growth rate


def test_growth_rate_multiple_phases():
    """Test growth rate detection with multiple growth phases."""
    # Complex fermentation with lag, exponential, diauxic, and stationary phases
    time = [0, 2, 4, 6, 8, 10, 12, 14, 16, 18, 20, 22, 24, 26, 28, 30]
    biomass = [
        0.1,
        0.12,
        0.15,  # Lag phase (0-4h)
        0.3,
        0.8,
        2.2,  # First exponential (4-10h)
        2.5,
        2.8,
        3.0,  # Diauxic shift (10-16h)
        3.5,
        4.2,
        5.1,  # Second exponential (16-22h)
        5.2,
        5.3,
        5.4,
        5.4,  # Stationary (22-30h)
    ]

    calc = BioprocessCalculator()
    result = calc.calculate_growth_rate(time, biomass)

    # Should detect one of the exponential phases
    assert result["growth_rate"] is not None
    assert result["growth_rate"] > 0.05  # Should be significant growth
    assert result["exponential_phase"][0] is not None
    # The specific phase selected may vary, but should be reasonable
    assert result["exponential_phase"][0] < 22.0  # Should not be in stationary phase


def test_growth_rate_edge_case_fallback():
    """Test fallback to original algorithm when no windows meet criteria."""
    # Data where all growth rates are below minimum threshold
    time = [0, 4, 8, 12, 16]
    biomass = [100.0, 100.01, 100.02, 100.03, 100.04]  # Very slow growth

    calc = BioprocessCalculator()
    result = calc.calculate_growth_rate(time, biomass)

    # Should fall back to original algorithm and still return a result
    assert result["growth_rate"] is not None or result["error"] is not None
    if result["growth_rate"] is not None:
        assert result["growth_rate"] > 0  # Should be positive
        assert result["r_squared"] is not None


def test_growth_rate_ratio_enforcement():
    """Test that algorithm rejects windows with growth rates >30% below maximum.

    Verifies that even if a window has significantly better R², it won't be
    selected if its growth rate is less than 70% of the maximum growth rate.
    """
    # High growth phase (0-12h): growth ~0.30 h⁻¹, moderate R²
    high_growth_time = [0, 4, 8, 12]
    high_growth_biomass = [0.1, 0.4, 1.6, 6.4]  # ~0.30 h⁻¹ growth

    # Low growth phase (16-28h): growth ~0.08 h⁻¹ (<30% of max), high R²
    low_growth_time = [16, 20, 24, 28]
    low_growth_biomass = [10.0, 11.0, 12.1, 13.31]  # Very linear, ~0.08 h⁻¹

    # Combine phases
    time = high_growth_time + low_growth_time
    biomass = high_growth_biomass + low_growth_biomass

    calc = BioprocessCalculator()
    result = calc.calculate_growth_rate(time, biomass)

    # Should select high growth window despite potentially lower R²
    assert result["growth_rate"] is not None
    assert result["exponential_phase"][0] <= 4.0  # Should be in high growth phase
    assert result["growth_rate"] > 0.25  # Should be the high growth rate

    # Verify we're not getting the low growth rate
    assert result["growth_rate"] > 0.15  # Much higher than ~0.08 h⁻¹
