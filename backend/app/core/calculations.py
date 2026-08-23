"""Bioprocess calculations for growth, yield, and peak detection."""

import numpy as np
from scipy.signal import find_peaks


class BioprocessCalculator:
    """Bioprocess-specific calculations handling sparse data."""

    @staticmethod
    def _select_best_growth_window(valid_windows, t, log_x, window_size):
        """Select best growth window using dual criteria: growth rate and R²."""
        R2_IMPROVEMENT_THRESHOLD = 0.05
        GROWTH_RATE_RATIO_MIN = 0.7

        if not valid_windows:
            return BioprocessCalculator._fallback_window_search(t, log_x, window_size)

        max_growth_window = max(valid_windows, key=lambda x: x["slope"])
        max_growth_rate = max_growth_window["slope"]
        min_acceptable_growth = max_growth_rate * GROWTH_RATE_RATIO_MIN
        windows_by_r2 = sorted(valid_windows, key=lambda x: -x["r2"])

        for window in windows_by_r2:
            if window == max_growth_window:
                continue
            r2_improvement = window["r2"] - max_growth_window["r2"]
            # Prefer higher R² only if growth rate stays biologically meaningful
            if r2_improvement > R2_IMPROVEMENT_THRESHOLD:
                if window["slope"] >= min_acceptable_growth:
                    return window["r2"], window["slope"], window["range"]

        return max_growth_window["r2"], max_growth_window["slope"], max_growth_window["range"]

    @staticmethod
    def _fallback_window_search(t, log_x, window_size):
        """Find best growth window when no windows meet initial criteria."""
        best_r2 = 0
        best_slope = 0
        best_range = (0, 0)

        for i in range(len(t) - window_size + 1):
            t_window = t[i : i + window_size]
            log_x_window = log_x[i : i + window_size]

            coeffs = np.polyfit(t_window, log_x_window, 1)
            slope = coeffs[0]

            y_pred = np.polyval(coeffs, t_window)
            ss_res = np.sum((log_x_window - y_pred) ** 2)
            ss_tot = np.sum((log_x_window - np.mean(log_x_window)) ** 2)
            r2 = 1 - (ss_res / (ss_tot + 1e-10))

            if r2 > best_r2 and slope > 0:
                best_r2 = r2
                best_slope = slope
                best_range = (float(t[i]), float(t[i + window_size - 1]))

        return best_r2, best_slope, best_range

    @staticmethod
    def calculate_growth_rate(time: list[float], biomass: list[float]) -> dict:
        """Calculate specific growth rate (μ) during exponential phase via sliding window."""
        if len(time) < 3 or len(biomass) < 3:
            return {
                "growth_rate": None,
                "r_squared": None,
                "exponential_phase": (None, None),
                "doubling_time": None,
                "error": "Insufficient data points",
            }

        valid_pairs = [(t, b) for t, b in zip(time, biomass) if b is not None and b > 0]
        if len(valid_pairs) < 3:
            return {
                "growth_rate": None,
                "r_squared": None,
                "exponential_phase": (None, None),
                "doubling_time": None,
                "error": "Insufficient valid data points",
            }

        t, x = zip(*valid_pairs)
        t = np.array(t)
        x = np.array(x)
        log_x = np.log(x)

        # Two-pass: first filters for significant growth (>MIN_GROWTH_RATE) with good fit,
        # then selects window prioritizing max growth rate over R² alone
        window_size = min(5, len(t))
        MIN_GROWTH_RATE = 0.05
        MIN_R2 = 0.95

        valid_windows = []

        for i in range(len(t) - window_size + 1):
            t_window = t[i : i + window_size]
            log_x_window = log_x[i : i + window_size]

            coeffs = np.polyfit(t_window, log_x_window, 1)
            slope = coeffs[0]

            y_pred = np.polyval(coeffs, t_window)
            ss_res = np.sum((log_x_window - y_pred) ** 2)
            ss_tot = np.sum((log_x_window - np.mean(log_x_window)) ** 2)
            r2 = 1 - (ss_res / (ss_tot + 1e-10))

            if slope > MIN_GROWTH_RATE and r2 > MIN_R2:
                valid_windows.append(
                    {
                        "index": i,
                        "slope": slope,
                        "r2": r2,
                        "range": (float(t[i]), float(t[i + window_size - 1])),
                    }
                )

        best_r2, best_slope, best_range = BioprocessCalculator._select_best_growth_window(
            valid_windows, t, log_x, window_size
        )

        return {
            "growth_rate": best_slope if best_slope > 0 else None,
            "r_squared": best_r2,
            "exponential_phase": best_range,
            "doubling_time": np.log(2) / best_slope if best_slope > 0 else None,
        }

    @staticmethod
    def calculate_yield(
        product: list[float],
        substrate: list[float],
        time: list[float],
    ) -> dict:
        """Calculate yield coefficient from initial/final product and substrate values."""
        valid_product = [(t, p) for t, p in zip(time, product) if p is not None]
        valid_substrate = [(t, s) for t, s in zip(time, substrate) if s is not None]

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
        valid_product = [(t, p) for t, p in zip(time, product) if p is not None]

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
        valid_pairs = [(t, v) for t, v in zip(time, values) if v is not None]

        if len(valid_pairs) < 3:
            return {"peak_indices": [], "peak_times": [], "peak_values": []}

        t, v = zip(*valid_pairs)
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
