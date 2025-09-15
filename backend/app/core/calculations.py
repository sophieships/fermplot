"""Bioprocess calculations for growth, yield, and peak detection."""

import numpy as np
import pandas as pd
from scipy.signal import find_peaks
from scipy.interpolate import interp1d
from typing import Dict, List, Tuple, Optional

class BioprocessCalculator:
    """Bioprocess-specific calculations handling sparse data."""

    def _select_best_growth_window(self, valid_windows, t, log_x, window_size):
        """Select best window using dual criteria: growth rate and R².

        Prioritizes windows with maximum growth rate. Alternative windows
        are only selected if they have both:
        1. Significantly better R² (>5% improvement)
        2. Growth rate within 30% of maximum (≥70% of max rate)

        This prevents selection of transition/averaged windows that may
        have good fits but don't represent true exponential growth.

        Args:
            valid_windows: List of valid window dictionaries with 'r2', 'slope', 'range'
            t: Time array for fallback algorithm
            log_x: Log biomass array for fallback algorithm
            window_size: Window size for fallback algorithm

        Returns:
            Tuple of (best_r2, best_slope, best_range)
        """
        # Constants for dual-criteria selection
        R2_IMPROVEMENT_THRESHOLD = 0.05  # Minimum R² improvement to consider switch
        GROWTH_RATE_RATIO_MIN = 0.7      # Must be within 30% of max (≥70% of max)

        if not valid_windows:
            # Fallback to original algorithm if no windows meet criteria
            best_r2 = 0
            best_slope = 0
            best_range = (0, 0)

            for i in range(len(t) - window_size + 1):
                t_window = t[i:i+window_size]
                log_x_window = log_x[i:i+window_size]

                coeffs = np.polyfit(t_window, log_x_window, 1)
                slope = coeffs[0]

                y_pred = np.polyval(coeffs, t_window)
                ss_res = np.sum((log_x_window - y_pred) ** 2)
                ss_tot = np.sum((log_x_window - np.mean(log_x_window)) ** 2)
                r2 = 1 - (ss_res / (ss_tot + 1e-10))

                if r2 > best_r2 and slope > 0:
                    best_r2 = r2
                    best_slope = slope
                    best_range = (float(t[i]), float(t[i+window_size-1]))

            return best_r2, best_slope, best_range
        else:
            # Find window with maximum growth rate (biological baseline)
            max_growth_window = max(valid_windows, key=lambda x: x['slope'])
            max_growth_rate = max_growth_window['slope']

            # Calculate minimum acceptable growth rate (within 30% of max)
            min_acceptable_growth = max_growth_rate * GROWTH_RATE_RATIO_MIN

            # Sort by R² descending for evaluation
            windows_by_r2 = sorted(valid_windows, key=lambda x: -x['r2'])

            # Check if any window with better R² meets both criteria
            for window in windows_by_r2:
                if window == max_growth_window:
                    continue

                r2_improvement = window['r2'] - max_growth_window['r2']

                # Must have BOTH better R² AND similar growth rate
                if (r2_improvement > R2_IMPROVEMENT_THRESHOLD and
                    window['slope'] >= min_acceptable_growth):
                    return window['r2'], window['slope'], window['range']

            # Default to maximum growth rate window (most biological)
            return max_growth_window['r2'], max_growth_window['slope'], max_growth_window['range']
    
    @staticmethod
    def calculate_growth_rate(time: List[float], biomass: List[float]) -> Dict:
        """Calculate specific growth rate (μ) during exponential phase.

        Uses a two-pass sliding-window approach with dual-criteria selection to
        identify biologically relevant exponential growth phases:

        1. First pass: Filter windows with significant growth rates (>0.05 h⁻¹)
           and good fits (R² > 0.95) to exclude stationary phase segments.

        2. Second pass: Prioritize maximum growth rate window. Alternative windows
           are only selected if they have BOTH:
           - R² improvement > 5%
           - Growth rate ≥ 70% of maximum (within 30% difference)

        This prevents selection of transition/averaged windows that may have good
        fits but don't represent true exponential growth phases.

        Args:
            time: Time points in hours.
            biomass: Biomass or OD-like values at the given times. None or
                non-positive entries are ignored for the regression.

        Returns:
            Dict with keys:
            - growth_rate: Best-fit slope (1/h) over the detected exponential phase,
              or None when not enough valid points exist.
            - r_squared: Coefficient of determination for that window, or None.
            - exponential_phase: Tuple ``(start_hour, end_hour)`` representing the
              window where the fit was computed, or ``(None, None)``.
            - doubling_time: ``ln(2) / growth_rate`` if growth_rate > 0, else None.
            - error: Optional error message when inputs are insufficient.
        """
        if len(time) < 3 or len(biomass) < 3:
            return {
                'growth_rate': None,
                'r_squared': None,
                'exponential_phase': (None, None),
                'doubling_time': None,
                'error': 'Insufficient data points'
            }
        
        # Remove None values
        valid_pairs = [(t, b) for t, b in zip(time, biomass) if b is not None and b > 0]
        if len(valid_pairs) < 3:
            return {
                'growth_rate': None,
                'r_squared': None,
                'exponential_phase': (None, None),
                'doubling_time': None,
                'error': 'Insufficient valid data points'
            }
        
        t, x = zip(*valid_pairs)
        t = np.array(t)
        x = np.array(x)
        
        # Take log of biomass
        log_x = np.log(x)
        
        # Find exponential phase using two-pass sliding window approach
        window_size = min(5, len(t))  # Adjust window size for sparse data
        MIN_GROWTH_RATE = 0.05  # Minimum growth rate to consider exponential phase (1/h)
        R2_TOLERANCE = 0.01     # R² similarity threshold for preferring earlier windows
        MIN_R2 = 0.95           # Minimum R² to consider a good fit

        # First pass: identify windows with significant growth rates
        valid_windows = []

        for i in range(len(t) - window_size + 1):
            t_window = t[i:i+window_size]
            log_x_window = log_x[i:i+window_size]

            # Linear regression
            coeffs = np.polyfit(t_window, log_x_window, 1)
            slope = coeffs[0]

            # Calculate R²
            y_pred = np.polyval(coeffs, t_window)
            ss_res = np.sum((log_x_window - y_pred) ** 2)
            ss_tot = np.sum((log_x_window - np.mean(log_x_window)) ** 2)
            r2 = 1 - (ss_res / (ss_tot + 1e-10))

            # Only consider windows with significant growth rate and good fit
            if slope > MIN_GROWTH_RATE and r2 > MIN_R2:
                valid_windows.append({
                    'index': i,
                    'slope': slope,
                    'r2': r2,
                    'range': (float(t[i]), float(t[i+window_size-1]))
                })

        # Second pass: select best window from valid candidates
        calc_instance = BioprocessCalculator()
        best_r2, best_slope, best_range = calc_instance._select_best_growth_window(
            valid_windows, t, log_x, window_size
        )
        
        return {
            'growth_rate': best_slope if best_slope > 0 else None,
            'r_squared': best_r2,
            'exponential_phase': best_range,
            'doubling_time': np.log(2) / best_slope if best_slope > 0 else None
        }
    
    @staticmethod
    def calculate_yield(
        product: List[float], 
        substrate: List[float],
        time: List[float]
    ) -> Dict:
        """Calculate yield coefficient accounting for sparse measurements.

        The algorithm selects the initial and final values by minimum and
        maximum time, respectively, then computes:

        ``yield = (product_final - product_initial) / (substrate_initial - substrate_final)``

        Args:
            product: Product values at the given times (may contain None).
            substrate: Substrate values at the given times (may contain None).
            time: Time points corresponding to product/substrate entries.

        Returns:
            Dict with keys:
            - yield: Calculated yield or 0 if no substrate was consumed.
            - substrate_consumed: ``substrate_initial - substrate_final`` (>= 0).
            - product_formed: ``product_final - product_initial``.
            - error: Optional error message when no valid data exists.
        """
        # Remove None values and align time points
        valid_product = [(t, p) for t, p in zip(time, product) if p is not None]
        valid_substrate = [(t, s) for t, s in zip(time, substrate) if s is not None]
        
        if not valid_product or not valid_substrate:
            return {'yield': None, 'error': 'No valid data'}
        
        # Get initial and final values
        product_initial = min(valid_product, key=lambda x: x[0])[1]
        product_final = max(valid_product, key=lambda x: x[0])[1]
        substrate_initial = min(valid_substrate, key=lambda x: x[0])[1]
        substrate_final = max(valid_substrate, key=lambda x: x[0])[1]
        
        substrate_consumed = substrate_initial - substrate_final
        product_formed = product_final - product_initial
        
        if substrate_consumed <= 0:
            return {'yield': 0, 'substrate_consumed': 0, 'product_formed': product_formed}
        
        return {
            'yield': product_formed / substrate_consumed,
            'substrate_consumed': substrate_consumed,
            'product_formed': product_formed
        }
    
    @staticmethod
    def detect_peaks(time: List[float], values: List[float]) -> Dict:
        """Detect peaks in sparse time-series data.

        Uses ``scipy.signal.find_peaks`` with a height threshold at the mean of
        the valid values and a minimum distance proportional to the data length.

        Args:
            time: Time points in hours.
            values: Series values; None entries are ignored.

        Returns:
            Dict with keys:
            - peak_indices: Indices (into the filtered arrays) of detected peaks.
            - peak_times: Times at which peaks occur.
            - peak_values: Values at the detected peaks.
        """
        # Remove None values
        valid_pairs = [(t, v) for t, v in zip(time, values) if v is not None]
        
        if len(valid_pairs) < 3:
            return {'peak_indices': [], 'peak_times': [], 'peak_values': []}
        
        t, v = zip(*valid_pairs)
        v_array = np.array(v)
        
        # Detect peaks
        peaks, properties = find_peaks(
            v_array, 
            height=np.mean(v_array),
            distance=max(1, len(v_array) // 10)  # Minimum distance between peaks
        )
        
        peak_times = [t[i] for i in peaks]
        peak_values = [v[i] for i in peaks]
        
        return {
            'peak_indices': peaks.tolist(),
            'peak_times': peak_times,
            'peak_values': peak_values
        }
