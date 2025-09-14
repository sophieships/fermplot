"""CSV parsing utilities for multi-frequency bioprocess measurements."""

import pandas as pd
import numpy as np
from typing import Dict, List, Any, Tuple, Optional
import logging
import re

logger = logging.getLogger(__name__)

class CSVProcessor:
    """Parse bioprocess CSV files with multiple time columns and rates.

    Supported CSV format:
    - Multiple time columns for different measurement frequencies
    - Online sensors (DO, pH, Temperature) at ~0.02h intervals
    - Offline measurements (OD 600, Product) at ~4h intervals
    - Automatic time column detection and grouping
    - Unit extraction from column headers (e.g., "DO (%)", "OD 600")
    - Mixed sampling rates within the same file
    - Headers with units in parentheses format

    Expected structure:
    Time (h) | DO (%) | pH | Time (h) | OD 600 | Product (mg/L)
    0.00     | 100.0  | 7.0| 0.0      | 0.1    | 0.0
    0.02     | 99.5   | 7.0| 4.0      | 1.2    | 5.2

    Output format:
    - Normalized time-series data grouped by variable
    - Standardized variable names for database storage
    - Original display names preserved
    - Units extracted and stored separately.
    """
    
    def __init__(self):
        """Initialize compiled patterns for time column detection."""
        # Match hour-based time columns like: "Time (h)", "Time (h).1"
        self.time_hours_pattern = re.compile(r'^\s*\ufeff?time\s*\(h\)(?:\.\d+)?\s*$', re.IGNORECASE)
        # Match timestamp-based time columns like: "Timestamp", "Timestamp.1"
        self.timestamp_pattern = re.compile(r'^\s*timestamp(?:\.\d+)?\s*$', re.IGNORECASE)
        
    def process_file(self, file_path: str) -> Dict[str, Any]:
        """Parse CSV with multiple time columns and sampling frequencies.

        Args:
            file_path: Path to a CSV file to parse.

        Returns:
            A dict with the following keys:
            - success: True if parsing succeeded, False otherwise.
            - measurements: Flat list of measurement dicts with keys
              ``variable_name``, ``variable_display_name``, ``time_hours``,
              ``value``, and optional ``unit``.
            - unified_time: Sorted list of unique time points (hours) across
              all variables.
            - variables: List of per-variable series dicts with fields
              ``variable_name``, ``variable_display_name``, ``unit``,
              ``times`` (sorted), and ``values`` (aligned with times).
            - metadata: Summary information such as counts, time range, and
              original column headers.

        Raises:
            Exception: Any unexpected error will be caught and returned as
            ``success=False`` with an ``error`` message in the payload.

        Examples:
            >>> proc = CSVProcessor()
            >>> out = proc.process_file('data.csv')
            >>> out['success']
            True
        """
        try:
            # Read CSV
            # Read with utf-8-sig to handle potential BOM in first header
            df = pd.read_csv(file_path, encoding='utf-8-sig')
            
            # Identify time columns and their associated variables
            time_groups = self._identify_time_groups(df)
            
            # Process each time group
            all_measurements = []
            unified_time_points = set()
            
            # First pass: build raw measurements and collect global timestamp base if present
            all_measurements_raw = []
            global_ts_base = None

            for time_col_idx, group in time_groups.items():
                time_col_name = df.columns[time_col_idx]
                variable_cols = group['variables']
                kind = group['kind']  # 'hours' or 'timestamp'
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
                        time_cell = row.iloc[0]
                        val_cell = row.iloc[1]
                        try:
                            var_val = float(val_cell)
                        except Exception:
                            # Skip non-numeric measurements for MVP
                            continue

                        if kind == 'hours':
                            try:
                                time_hours = float(time_cell)
                            except Exception:
                                continue
                            unified_time_points.add(time_hours)
                            all_measurements_raw.append({
                                'kind': 'hours',
                                'time_hours': time_hours,
                                'variable_name': self._standardize_name(var_col_name),
                                'variable_display_name': var_col_name,
                                'value': var_val,
                                'unit': unit
                            })
                        else:
                            # Timestamp: parse and collect global base
                            ts = pd.to_datetime(time_cell, utc=True, errors='coerce')
                            if pd.isna(ts):
                                continue
                            ts_py = ts.to_pydatetime()
                            if (global_ts_base is None) or (ts_py < global_ts_base):
                                global_ts_base = ts_py
                            all_measurements_raw.append({
                                'kind': 'timestamp',
                                'timestamp': ts_py,
                                'variable_name': self._standardize_name(var_col_name),
                                'variable_display_name': var_col_name,
                                'value': var_val,
                                'unit': unit
                            })
            
            # Second pass: convert timestamp rows to hours relative to global base
            all_measurements = []
            if global_ts_base is not None:
                for m in all_measurements_raw:
                    if m['kind'] == 'timestamp':
                        hours = (m['timestamp'] - global_ts_base).total_seconds() / 3600.0
                        m2 = m.copy()
                        m2['time_hours'] = hours
                        del m2['timestamp']
                        del m2['kind']
                        all_measurements.append(m2)
                        unified_time_points.add(hours)
                    else:
                        # hours-kind stays as-is
                        m2 = m.copy()
                        del m2['kind']
                        all_measurements.append(m2)
                        unified_time_points.add(m2['time_hours'])
            else:
                # No timestamps present; keep hours-only
                for m in all_measurements_raw:
                    if m['kind'] == 'hours':
                        m2 = m.copy()
                        del m2['kind']
                        all_measurements.append(m2)
                        unified_time_points.add(m2['time_hours'])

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
    
    def _identify_time_groups(self, df: pd.DataFrame) -> Dict[int, Dict[str, Any]]:
        """Identify time columns and their dependent measurement columns.

        Scans headers to find hour-based (e.g., ``Time (h)``, case-insensitive)
        and timestamp-based (``Timestamp``) time columns. Columns to the right
        of a time column belong to that group until the next time column is found.

        Args:
            df: DataFrame read from the CSV.

        Returns:
            Mapping of time-column index to a dict with:
            - kind: ``'hours'`` or ``'timestamp'``
            - variables: List of column indices belonging to this time group
        """
        time_groups: Dict[int, Dict[str, Any]] = {}
        current_time_col = None
        current_kind = None

        for i, col in enumerate(df.columns):
            if self.time_hours_pattern.search(str(col)):
                current_time_col = i
                current_kind = 'hours'
                time_groups[i] = {'kind': current_kind, 'variables': []}
            elif self.timestamp_pattern.search(str(col)):
                current_time_col = i
                current_kind = 'timestamp'
                time_groups[i] = {'kind': current_kind, 'variables': []}
            elif current_time_col is not None:
                # This column belongs to the current time group
                if not self.time_hours_pattern.search(str(col)) and not self.timestamp_pattern.search(str(col)):
                    if df.iloc[:, i].notna().any():
                        time_groups[current_time_col]['variables'].append(i)

        return time_groups
    
    def _extract_unit(self, column_name: str) -> Optional[str]:
        """Extract a unit symbol from a column header.

        Args:
            column_name: Raw column header (e.g., ``'DO (%)'``).

        Returns:
            The unit string found inside parentheses (e.g., ``'%'``), or None
            if no unit pattern is present.
        """
        match = re.search(r'\(([^)]+)\)', column_name)
        return match.group(1) if match else None
    
    def _standardize_name(self, column_name: str) -> str:
        """Create standardized variable name for database storage.

        Removes a trailing unit in parentheses and converts to ``snake_case``
        using ASCII letters, digits, and underscores.

        Args:
            column_name: Raw column header.

        Returns:
            Normalized variable name suitable for use as an identifier.
        """
        # Remove units in parentheses
        name = re.sub(r'\([^)]+\)', '', column_name)
        # Convert to snake_case
        name = name.strip().lower()
        name = re.sub(r'[^\w\s]', '', name)
        name = re.sub(r'\s+', '_', name)
        return name
    
    def _group_by_variable(self, measurements: List[Dict]) -> List[Dict]:
        """Group flat measurements into per-variable time series.

        Args:
            measurements: List of dicts with keys
                ``variable_name``, ``variable_display_name``, ``time_hours``,
                ``value``, and optional ``unit``.

        Returns:
            List of series dicts, one per variable, with fields:
            ``variable_name``, ``variable_display_name``, ``unit``,
            ``times`` (sorted), and ``values`` (aligned with times).
        """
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
    
    def _is_time_column(self, name: str) -> bool:
        """Return True if the column name matches a supported time header."""
        s = str(name)
        return bool(self.time_hours_pattern.search(s) or self.timestamp_pattern.search(s))

    def validate_csv(self, df: pd.DataFrame) -> List[str]:
        """Validate that a CSV-like DataFrame has the expected structure.

        Args:
            df: DataFrame representing CSV contents.

        Returns:
            A list of human-readable error messages. Empty list means the CSV
            satisfies minimum structural requirements.
        """
        errors = []
        
        # Check for at least one time column
        time_cols = [col for col in df.columns if self._is_time_column(col)]
        if not time_cols:
            errors.append("No time column found (expected 'Time (h)' or similar)")
        
        # Check for numeric data
        non_time_cols = [col for col in df.columns if not self._is_time_column(col)]
        if not non_time_cols:
            errors.append("No measurement columns found")
        
        # Check if columns have any non-null data
        for col in non_time_cols:
            if df[col].notna().sum() == 0:
                errors.append(f"Column '{col}' has no data")
        
        return errors
