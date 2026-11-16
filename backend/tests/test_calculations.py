import numpy as np

from app.core.calculations import BioprocessCalculator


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
