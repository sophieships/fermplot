import pandas as pd
import numpy as np
from typing import Dict, List, Any, Tuple, Optional
import logging
import re

logger = logging.getLogger(__name__)

class CSVProcessor:
    """
    Handles complex bioprocess CSV parsing with multiple time columns.
    
    Supported CSV Format:
    - Multiple time columns for different measurement frequencies
    - Online sensors (DO, pH, Temperature) at ~0.02h intervals  
    - Offline measurements (OD 600, Product) at ~4h intervals
    - Automatic time column detection and grouping
    - Unit extraction from column headers (e.g., "DO (%)", "OD 600")
    - Mixed sampling rates within same file
    - Headers with units in parentheses format
    
    Expected Structure:
    Time (h) | DO (%) | pH | Time (h) | OD 600 | Product (mg/L)
    0.00     | 100.0  | 7.0| 0.0      | 0.1    | 0.0
    0.02     | 99.5   | 7.0| 4.0      | 1.2    | 5.2
    
    Output Format:
    - Normalized time series data grouped by variable
    - Standardized variable names for database storage
    - Original display names preserved
    - Units extracted and stored separately
    """
    
    def __init__(self):
        self.time_pattern = re.compile(r'time\s*\(h\)', re.IGNORECASE)
        
    def process_file(self, file_path: str) -> Dict[str, Any]:
        """Parse CSV with multiple time columns and different sampling frequencies"""
        try:
            # Read CSV
            df = pd.read_csv(file_path)
            
            # Identify time columns and their associated variables
            time_groups = self._identify_time_groups(df)
            
            # Process each time group
            all_measurements = []
            unified_time_points = set()
            
            for time_col_idx, variable_cols in time_groups.items():
                time_col_name = df.columns[time_col_idx]
                for var_col_idx in variable_cols:
                    var_col_name = df.columns[var_col_idx]

                    # Extract unit from column name if present
                    unit = self._extract_unit(var_col_name)

                    # Build a two-column view by POSITION (not name) to handle duplicate
                    # column labels like repeated "Time (h)" blocks in the CSV.
                    # Using iloc avoids selecting all columns that share the same label.
                    subset = df.iloc[:, [time_col_idx, var_col_idx]].dropna()

                    # Create measurements for rows with both time and value present
                    for _, row in subset.iterrows():
                        # Access by position to avoid ambiguity with duplicate labels
                        time_val = float(row.iloc[0])
                        var_val = float(row.iloc[1])
                        unified_time_points.add(time_val)
                        all_measurements.append({
                            'time_hours': time_val,
                            'variable_name': self._standardize_name(var_col_name),
                            'variable_display_name': var_col_name,  # Preserve original
                            'value': var_val,
                            'unit': unit
                        })
            
            # Sort time points
            unified_time = sorted(list(unified_time_points))
            
            # Group measurements by variable
            variables_data = self._group_by_variable(all_measurements)
            
            # Calculate metadata
            metadata = {
                'total_rows': len(df),
                'original_columns': list(df.columns),
                'time_columns_found': len(time_groups),
                'variables_found': len(variables_data),
                'time_range': [min(unified_time), max(unified_time)] if unified_time else [0, 0],
                'unified_time_points': len(unified_time)
            }
            
            return {
                'success': True,
                'measurements': all_measurements,
                'unified_time': unified_time,
                'variables': variables_data,
                'metadata': metadata
            }
            
        except Exception as e:
            logger.error(f"CSV processing failed: {str(e)}")
            return {
                'success': False,
                'error': str(e),
                'measurements': [],
                'metadata': {}
            }
    
    def _identify_time_groups(self, df: pd.DataFrame) -> Dict[int, List[int]]:
        """Identify time columns and their associated measurement columns"""
        time_groups = {}
        current_time_col = None
        
        for i, col in enumerate(df.columns):
            if self.time_pattern.search(col):
                # Found a time column
                current_time_col = i
                time_groups[i] = []
            elif current_time_col is not None:
                # This column belongs to the current time group
                # Check if it's not another time column and has data
                if not self.time_pattern.search(col) and df[col].notna().any():
                    time_groups[current_time_col].append(i)
        
        return time_groups
    
    def _extract_unit(self, column_name: str) -> Optional[str]:
        """Extract unit from column name (e.g., 'DO (%)' -> '%')"""
        match = re.search(r'\(([^)]+)\)', column_name)
        return match.group(1) if match else None
    
    def _standardize_name(self, column_name: str) -> str:
        """Create standardized variable name for database storage"""
        # Remove units in parentheses
        name = re.sub(r'\([^)]+\)', '', column_name)
        # Convert to snake_case
        name = name.strip().lower()
        name = re.sub(r'[^\w\s]', '', name)
        name = re.sub(r'\s+', '_', name)
        return name
    
    def _group_by_variable(self, measurements: List[Dict]) -> List[Dict]:
        """Group measurements by variable for time series format"""
        from collections import defaultdict
        
        grouped = defaultdict(lambda: {
            'times': [],
            'values': [],
            'display_name': '',
            'unit': None
        })
        
        for m in measurements:
            var_name = m['variable_name']
            grouped[var_name]['times'].append(m['time_hours'])
            grouped[var_name]['values'].append(m['value'])
            grouped[var_name]['display_name'] = m['variable_display_name']
            grouped[var_name]['unit'] = m['unit']
        
        # Convert to list format
        result = []
        for var_name, data in grouped.items():
            # Sort by time
            sorted_pairs = sorted(zip(data['times'], data['values']))
            times, values = zip(*sorted_pairs) if sorted_pairs else ([], [])
            
            result.append({
                'variable_name': var_name,
                'variable_display_name': data['display_name'],
                'unit': data['unit'],
                'times': list(times),
                'values': list(values)
            })
        
        return result
    
    def validate_csv(self, df: pd.DataFrame) -> List[str]:
        """Validate CSV has required structure"""
        errors = []
        
        # Check for at least one time column
        time_cols = [col for col in df.columns if self.time_pattern.search(col)]
        if not time_cols:
            errors.append("No time column found (expected 'Time (h)' or similar)")
        
        # Check for numeric data
        non_time_cols = [col for col in df.columns if not self.time_pattern.search(col)]
        if not non_time_cols:
            errors.append("No measurement columns found")
        
        # Check if columns have any non-null data
        for col in non_time_cols:
            if df[col].notna().sum() == 0:
                errors.append(f"Column '{col}' has no data")
        
        return errors
