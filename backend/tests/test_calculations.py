import numpy as np
from app.core.calculations import BioprocessCalculator


def test_growth_rate_with_sparse_data():
    time = [0, 4, 8, 12, 16, 20]
    biomass = [0.1, 0.4, 1.6, 5.5, 15.9, 47.6]

    calc = BioprocessCalculator()
    result = calc.calculate_growth_rate(time, biomass)

    assert result["growth_rate"] is not None
    assert result["growth_rate"] > 0
    assert result["r_squared"] > 0.9
    assert result["doubling_time"] is not None
    assert result["doubling_time"] > 0
    assert result["exponential_phase"][0] is not None
    assert result["exponential_phase"][1] is not None

    assert 0.2 < result["growth_rate"] < 0.4


def test_growth_rate_insufficient_data():
    time = [0, 4]
    biomass = [0.1, 0.4]

    calc = BioprocessCalculator()
    result = calc.calculate_growth_rate(time, biomass)

    assert result["growth_rate"] is None
    assert result["r_squared"] is None
    assert result["error"] == "Insufficient data points"


def test_growth_rate_with_none_values():
    time = [0, 4, 8, 12, 16, 20]
    biomass = [0.1, None, 1.6, 5.5, None, 47.6]

    calc = BioprocessCalculator()
    result = calc.calculate_growth_rate(time, biomass)

    assert result["growth_rate"] is not None or result["error"] is not None


def test_growth_rate_negative_biomass():
    time = [0, 4, 8, 12, 16, 20]
    biomass = [0, 0.4, -1.6, 5.5, 15.9, 47.6]

    calc = BioprocessCalculator()
    result = calc.calculate_growth_rate(time, biomass)

    assert result["growth_rate"] is not None or result["error"] is not None


def test_yield_calculation_with_different_time_points():
    product_time = [0, 4, 8, 12, 16]
    product = [0, 0.01, 0.02, 0.08, 0.24]

    substrate = [13.72, 12.52, 7.43, 0.01, 0.05]

    calc = BioprocessCalculator()
    result = calc.calculate_yield(product, product_time, substrate, product_time)

    assert result["yield"] is not None
    assert result["substrate_consumed"] > 0
    assert result["product_formed"] > 0

    expected_substrate_consumed = 13.72 - 0.05
    expected_product_formed = 0.24 - 0

    assert abs(result["substrate_consumed"] - expected_substrate_consumed) < 0.01
    assert abs(result["product_formed"] - expected_product_formed) < 0.01


def test_yield_uses_substrate_times_when_substrate_is_sampled_more_often():
    calc = BioprocessCalculator()
    result = calc.calculate_yield(
        product=[0.0, 5.0, 10.0],
        product_time=[0.0, 24.0, 48.0],
        substrate=[40.0 - 40.0 * hour / 48 for hour in range(49)],
        substrate_time=[float(hour) for hour in range(49)],
    )

    assert result["yield"] == 0.25
    assert result["substrate_consumed"] == 40.0
    assert result["product_formed"] == 10.0


def test_yield_uses_product_times_when_product_is_sampled_more_often():
    calc = BioprocessCalculator()
    result = calc.calculate_yield(
        product=[10.0 * hour / 48 for hour in range(49)],
        product_time=[float(hour) for hour in range(49)],
        substrate=[40.0, 0.0],
        substrate_time=[0.0, 48.0],
    )

    assert result["yield"] == 0.25
    assert result["substrate_consumed"] == 40.0
    assert result["product_formed"] == 10.0


def test_yield_calculation_reports_zero_substrate_consumption():
    product_time = [0, 4, 8, 12]
    product = [0, 0.1, 0.2, 0.3]
    substrate = [10.0, 10.0, 10.0, 10.0]

    calc = BioprocessCalculator()
    result = calc.calculate_yield(product, product_time, substrate, product_time)

    assert result["yield"] is None
    assert result["substrate_consumed"] == 0
    assert result["error_code"] == "non_positive_substrate_consumption"
    assert result["error"] == "Substrate consumption must be positive"


def test_yield_calculation_reports_negative_substrate_consumption():
    calc = BioprocessCalculator()
    result = calc.calculate_yield(
        product=[0.0, 0.3],
        product_time=[0.0, 4.0],
        substrate=[10.0, 12.0],
        substrate_time=[0.0, 4.0],
    )

    assert result["yield"] is None
    assert result["substrate_consumed"] == -2.0
    assert result["error_code"] == "non_positive_substrate_consumption"
    assert result["error"] == "Substrate consumption must be positive"


def test_yield_calculation_with_none_values():
    product_time = [0, 4, 8, 12]
    product = [None, 0.1, None, 0.3]
    substrate = [10.0, None, 8.0, 6.0]

    calc = BioprocessCalculator()
    result = calc.calculate_yield(product, product_time, substrate, product_time)

    assert result["yield"] is not None or result["error"] is not None


def test_productivity_calculation_with_sparse_product_data():
    time = [0, 8, 16]
    product = [0.0, 1.2, 3.2]

    calc = BioprocessCalculator()
    result = calc.calculate_productivity(product, time)

    assert result["productivity"] == 0.2
    assert result["product_formed"] == 3.2
    assert result["elapsed_time_hours"] == 16


def test_productivity_calculation_requires_two_points():
    calc = BioprocessCalculator()
    result = calc.calculate_productivity([1.0], [0])

    assert result["productivity"] is None
    assert result["error"] == "Insufficient product data points"


def test_peak_detection_simple_case():
    time = [0, 1, 2, 3, 4, 5, 6, 7, 8]
    values = [1, 2, 5, 3, 1, 4, 7, 2, 1]

    calc = BioprocessCalculator()
    result = calc.detect_peaks(time, values)

    assert len(result["peak_times"]) > 0
    assert len(result["peak_values"]) > 0
    assert len(result["peak_indices"]) > 0

    mean_value = np.mean(values)
    for peak_value in result["peak_values"]:
        assert peak_value >= mean_value


def test_peak_detection_no_peaks():
    time = [0, 1, 2, 3, 4]
    values = [1, 2, 3, 4, 5]

    calc = BioprocessCalculator()
    result = calc.detect_peaks(time, values)

    assert isinstance(result["peak_times"], list)
    assert isinstance(result["peak_values"], list)
    assert isinstance(result["peak_indices"], list)


def test_peak_detection_insufficient_data():
    time = [0, 1]
    values = [1, 2]

    calc = BioprocessCalculator()
    result = calc.detect_peaks(time, values)

    assert result["peak_times"] == []
    assert result["peak_values"] == []
    assert result["peak_indices"] == []


def test_peak_detection_with_none_values():
    time = [0, 1, 2, 3, 4, 5]
    values = [1, None, 5, 3, None, 2]

    calc = BioprocessCalculator()
    result = calc.detect_peaks(time, values)

    assert isinstance(result["peak_times"], list)
    assert isinstance(result["peak_values"], list)
    assert isinstance(result["peak_indices"], list)


def test_bioprocess_calculator_integration():
    time_hours = [0, 4, 8, 12, 16, 20, 24, 28, 32, 36, 40, 44, 48, 52, 56, 60, 64]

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

    growth_result = calc.calculate_growth_rate(time_hours, od_600)
    assert growth_result["growth_rate"] is not None
    assert growth_result["growth_rate"] > 0
    assert growth_result["doubling_time"] is not None

    yield_result = calc.calculate_yield(product, time_hours, glucose, time_hours)
    assert yield_result["yield"] is not None
    assert yield_result["substrate_consumed"] > 0
    assert yield_result["product_formed"] > 0

    peaks_result = calc.detect_peaks(time_hours, od_600)
    assert isinstance(peaks_result["peak_times"], list)
    assert isinstance(peaks_result["peak_values"], list)


def test_growth_rate_synthetic_data_01_case():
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

    assert result["growth_rate"] is not None
    assert result["exponential_phase"][0] < 20.0
    assert result["growth_rate"] > 0.25
    assert result["doubling_time"] < 5.0


def test_growth_rate_with_high_r2_stationary_phase():
    exp_time = [0, 4, 8, 12]
    exp_biomass = [0.1, 0.38, 1.47, 5.12]

    stat_time = [16, 20, 24, 28, 32, 36, 40]
    stat_biomass = [100.0, 100.5, 101.0, 101.5, 102.0, 102.5, 103.0]

    time = exp_time + stat_time
    biomass = exp_biomass + stat_biomass

    calc = BioprocessCalculator()
    result = calc.calculate_growth_rate(time, biomass)

    assert result["growth_rate"] is not None
    assert result["exponential_phase"][0] < 16.0
    assert result["growth_rate"] > 0.05


def test_growth_rate_similar_r2_prefer_earlier():
    early_time = [0, 4, 8, 12]
    early_biomass = [0.1, 0.4, 1.6, 6.4]

    late_time = [16, 20, 24, 28]
    late_biomass = [10.0, 14.0, 19.6, 27.4]

    transition_time = [32, 36, 40]
    transition_biomass = [30.0, 31.0, 32.0]

    time = early_time + late_time + transition_time
    biomass = early_biomass + late_biomass + transition_biomass

    calc = BioprocessCalculator()
    result = calc.calculate_growth_rate(time, biomass)

    assert result["growth_rate"] is not None
    assert result["exponential_phase"][0] <= 4.0
    assert result["growth_rate"] > 0.25


def test_growth_rate_multiple_phases():
    time = [0, 2, 4, 6, 8, 10, 12, 14, 16, 18, 20, 22, 24, 26, 28, 30]
    biomass = [
        0.1,
        0.12,
        0.15,
        0.3,
        0.8,
        2.2,
        2.5,
        2.8,
        3.0,
        3.5,
        4.2,
        5.1,
        5.2,
        5.3,
        5.4,
        5.4,
    ]

    calc = BioprocessCalculator()
    result = calc.calculate_growth_rate(time, biomass)

    assert result["growth_rate"] is not None
    assert result["growth_rate"] > 0.05
    assert result["exponential_phase"][0] is not None
    assert result["exponential_phase"][0] < 22.0


def test_growth_rate_edge_case_fallback():
    time = [0, 4, 8, 12, 16]
    biomass = [100.0, 100.01, 100.02, 100.03, 100.04]

    calc = BioprocessCalculator()
    result = calc.calculate_growth_rate(time, biomass)

    assert result["growth_rate"] is not None or result["error"] is not None
    if result["growth_rate"] is not None:
        assert result["growth_rate"] > 0
        assert result["r_squared"] is not None


def test_growth_rate_ratio_enforcement():
    high_growth_time = [0, 4, 8, 12]
    high_growth_biomass = [0.1, 0.4, 1.6, 6.4]

    low_growth_time = [16, 20, 24, 28]
    low_growth_biomass = [10.0, 11.0, 12.1, 13.31]

    time = high_growth_time + low_growth_time
    biomass = high_growth_biomass + low_growth_biomass

    calc = BioprocessCalculator()
    result = calc.calculate_growth_rate(time, biomass)

    assert result["growth_rate"] is not None
    assert result["exponential_phase"][0] <= 4.0
    assert result["growth_rate"] > 0.25

    assert result["growth_rate"] > 0.15
