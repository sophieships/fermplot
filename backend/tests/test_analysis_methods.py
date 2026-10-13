"""Tests for analysis method payloads."""

from __future__ import annotations

import json

import numpy as np

from app.services.analysis_methods import PeakMethod


class _PeakCalculator:
    """Calculator double that returns numpy scalars inside tuples and nested dicts."""

    @staticmethod
    def detect_peaks(times, values):
        return {
            "peak_indices": (np.int64(1),),
            "peak_times": [np.float64(1.0)],
            "peak_values": (np.float32(5.5),),
            "fit": {"height": np.float64(3.0), "valid": np.bool_(True)},
        }


def test_peak_method_stores_numpy_tuple_and_nested_dict_outputs_as_plain_json():
    result = PeakMethod(_PeakCalculator()).run(
        {
            "peak": {
                "code": "peak_metric",
                "display_name": "Peak Metric",
                "measurement_type_id": None,
                "times": [0.0, 1.0, 2.0],
                "values": [1.0, 5.5, 1.0],
                "qualities": ["good"],
                "units": ["g/L"],
                "measurement_ids": [],
            }
        }
    )

    assert json.dumps(result.result_specs[0]["series_outputs"], sort_keys=True) == (
        '{"fit": {"height": 3.0, "valid": true}, "peak_indices": [1], '
        '"peak_times": [1.0], "peak_values": [5.5]}'
    )
