"""Bioprocess calculations for growth, yield, and peak detection."""

import math
from dataclasses import dataclass

import numpy as np
from scipy.signal import find_peaks

LN_2 = math.log(2)
MIN_WINDOW_POINTS = 5
MIN_WINDOW_R_SQUARED = 0.95
SLOPE_TIE_TOLERANCE = 1e-9


@dataclass(frozen=True, slots=True)
class GrowthWindow:
    """Closed native-hour bounds of the chosen exponential window, or none.

    ``nonpositive_excluded`` counts the finite observations the search skipped because
    a logarithm needs a positive value.
    """

    start_hours: float | None
    end_hours: float | None
    nonpositive_excluded: int


class BioprocessCalculator:
    """Bioprocess-specific calculations handling sparse data."""

    @staticmethod
    def growth_window(time: list[float], biomass: list[float]) -> GrowthWindow:
        """Choose the steepest log-linear window in which the fitted biomass doubles.

        A candidate is, for each start point, the shortest run of at least
        ``min(5, n)`` consecutive finite positive points whose fitted slope times its
        span reaches ln 2. It qualifies with a positive slope and R² of at least 0.95.
        The steepest qualifying candidate wins and, among slopes within a relative
        1e-9 of it, the earliest. The fit only ranks candidates; callers compute the
        reported rate over the returned bounds.
        """
        finite = [
            (float(t), float(x))
            for t, x in zip(time, biomass, strict=True)
            if t is not None and x is not None and math.isfinite(t) and math.isfinite(x)
        ]
        points = sorted((pair for pair in finite if pair[1] > 0), key=lambda pair: pair[0])
        nonpositive = len(finite) - len(points)
        n = len(points)
        if n < 3:
            return GrowthWindow(None, None, nonpositive)

        # Times are offset to the first point so the prefix sums of t and t² keep their
        # low digits on long runs.
        t_array = np.array([pair[0] - points[0][0] for pair in points])
        y_array = np.log(np.array([pair[1] for pair in points]))
        t = t_array.tolist()
        st, sy, stt, sty, syy = (
            [0.0, *np.cumsum(terms).tolist()]
            for terms in (
                t_array,
                y_array,
                t_array * t_array,
                t_array * y_array,
                y_array * y_array,
            )
        )

        min_points = min(MIN_WINDOW_POINTS, n)
        candidates: list[tuple[float, int, int]] = []
        j = 0
        for i in range(n - min_points + 1):
            j = max(j, i + min_points - 1)
            while True:
                m = j - i + 1
                sum_t = st[j + 1] - st[i]
                sum_y = sy[j + 1] - sy[i]
                sxx = stt[j + 1] - stt[i] - sum_t * sum_t / m
                sxy = sty[j + 1] - sty[i] - sum_t * sum_y / m
                doubled = sxx > 0 and sxy / sxx * (t[j] - t[i]) >= LN_2
                if doubled or j == n - 1:
                    break
                j += 1
            if doubled:
                ss_y = syy[j + 1] - syy[i] - sum_y * sum_y / m
                if ss_y > 0 and sxy * sxy / (sxx * ss_y) >= MIN_WINDOW_R_SQUARED:
                    candidates.append((sxy / sxx, i, j))
        if not candidates:
            return GrowthWindow(None, None, nonpositive)

        steepest = max(slope for slope, _i, _j in candidates)
        _slope, i, j = next(
            candidate
            for candidate in candidates
            if candidate[0] >= steepest * (1 - SLOPE_TIE_TOLERANCE)
        )
        return GrowthWindow(points[i][0], points[j][0], nonpositive)

    @staticmethod
    def calculate_yield(
        product: list[float],
        product_time: list[float],
        substrate: list[float],
        substrate_time: list[float],
    ) -> dict:
        """Calculate yield coefficient from initial/final product and substrate values."""
        valid_product = [
            (t, p) for t, p in zip(product_time, product, strict=True) if p is not None
        ]
        valid_substrate = [
            (t, s) for t, s in zip(substrate_time, substrate, strict=True) if s is not None
        ]

        if not valid_product or not valid_substrate:
            return {"yield": None, "error": "No valid data"}

        product_initial = min(valid_product, key=lambda x: x[0])[1]
        product_final = max(valid_product, key=lambda x: x[0])[1]
        substrate_initial = min(valid_substrate, key=lambda x: x[0])[1]
        substrate_final = max(valid_substrate, key=lambda x: x[0])[1]

        substrate_consumed = substrate_initial - substrate_final
        product_formed = product_final - product_initial

        if substrate_consumed <= 0:
            return {
                "yield": None,
                "substrate_consumed": substrate_consumed,
                "product_formed": product_formed,
                "error_code": "non_positive_substrate_consumption",
                "error": "Substrate consumption must be positive",
            }

        return {
            "yield": product_formed / substrate_consumed,
            "substrate_consumed": substrate_consumed,
            "product_formed": product_formed,
        }

    @staticmethod
    def calculate_productivity(product: list[float], time: list[float]) -> dict:
        """Calculate average product formation rate over observed endpoints."""
        valid_product = [(t, p) for t, p in zip(time, product, strict=True) if p is not None]

        if len(valid_product) < 2:
            return {
                "productivity": None,
                "product_formed": None,
                "elapsed_time_hours": None,
                "error": "Insufficient product data points",
            }

        initial_time, product_initial = min(valid_product, key=lambda x: x[0])
        final_time, product_final = max(valid_product, key=lambda x: x[0])
        elapsed_time = final_time - initial_time

        if elapsed_time <= 0:
            return {
                "productivity": None,
                "product_formed": None,
                "elapsed_time_hours": elapsed_time,
                "error": "Elapsed time must be positive",
            }

        product_formed = product_final - product_initial
        return {
            "productivity": product_formed / elapsed_time,
            "product_formed": product_formed,
            "elapsed_time_hours": elapsed_time,
        }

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
