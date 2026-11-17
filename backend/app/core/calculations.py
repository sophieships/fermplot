"""Peak detection on sparse bioprocess series."""

import numpy as np
from scipy.signal import find_peaks


class BioprocessCalculator:
    """Bioprocess-specific calculations handling sparse data."""

    @staticmethod
    def detect_peaks(time: list[float], values: list[float]) -> dict:
        """Detect peaks in sparse time-series data using scipy.signal.find_peaks."""
        valid_pairs = [(t, v) for t, v in zip(time, values, strict=True) if v is not None]

        if len(valid_pairs) < 3:
            return {"peak_indices": [], "peak_times": [], "peak_values": []}

        t, v = zip(*valid_pairs, strict=True)
        v_array = np.array(v)

        peaks, properties = find_peaks(
            v_array, height=np.mean(v_array), distance=max(1, len(v_array) // 10)
        )

        peak_times = [t[i] for i in peaks]
        peak_values = [v[i] for i in peaks]

        return {
            "peak_indices": peaks.tolist(),
            "peak_times": peak_times,
            "peak_values": peak_values,
        }
