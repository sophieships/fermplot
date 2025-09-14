"""Bioprocess calculations for growth, yield, and peak detection."""

import numpy as np
import pandas as pd
from scipy.signal import find_peaks
from scipy.interpolate import interp1d
from typing import Dict, List, Tuple, Optional

class BioprocessCalculator:
    """Bioprocess-specific calculations handling sparse data."""
    
    @staticmethod
    def calculate_growth_rate(time: List[float], biomass: List[float]) -> Dict:
        """Calculate specific growth rate (μ) during exponential phase."""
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
        
        # Find exponential phase using sliding window
        window_size = min(5, len(t))  # Adjust window size for sparse data
        best_r2 = 0
        best_slope = 0
        best_range = (0, 0)
        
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
            
            if r2 > best_r2 and slope > 0:  # Only consider positive growth
                best_r2 = r2
                best_slope = slope
                best_range = (float(t[i]), float(t[i+window_size-1]))
        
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
        """Calculate yield coefficient accounting for sparse measurements."""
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
        """Detect peaks in sparse time-series data."""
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
