// Rule 3 of `lib/chart-rules.ts`: at most four significant figures, no trailing zeros.
const SIGNIFICANT_FIGURES = 4;

// Outside this band a plain decimal is a screenful of zeros, so exponent notation is used.
const DECIMAL_MIN = 1e-3;
const DECIMAL_MAX = 1e6;

export const NO_VALUE = '--';

/** `1.0e7`, not `1e7`: the decimal says the figure was rounded, not measured as a round number. */
function trimMantissa(mantissa: string): string {
  if (!mantissa.includes('.')) return `${mantissa}.0`;
  const trimmed = mantissa.replace(/0+$/, '');
  return trimmed.endsWith('.') ? `${trimmed}0` : trimmed;
}

function trimExponent(exponent: string): string {
  const sign = exponent.startsWith('-') ? '-' : '';
  const digits = exponent.replace(/^[+-]/, '').replace(/^0+(?=\d)/, '');
  return `e${sign}${digits}`;
}

export function formatMeasurementValue(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return NO_VALUE;
  if (value === 0) return '0';

  const magnitude = Math.abs(value);
  if (magnitude < DECIMAL_MIN || magnitude >= DECIMAL_MAX) {
    const [mantissa, exponent] = value.toExponential(SIGNIFICANT_FIGURES - 1).split('e');
    return `${trimMantissa(mantissa)}${trimExponent(exponent)}`;
  }

  // `String` of the rounded number drops the zeros `toPrecision` pads with, and inside the
  // decimal band it never uses exponent notation.
  return String(Number(value.toPrecision(SIGNIFICANT_FIGURES)));
}

export function formatMeasurement(value: number | null | undefined, unit?: string | null): string {
  const formatted = formatMeasurementValue(value);
  if (formatted === NO_VALUE || !unit) return formatted;
  return `${formatted} ${unit}`;
}

/** Always one decimal so `t = 186 h` and `t = 186.5 h` cannot appear side by side. */
export function formatElapsedHours(hours: number | null | undefined): string {
  if (hours == null || !Number.isFinite(hours)) return NO_VALUE;
  return `t = ${hours.toFixed(1)} h`;
}
