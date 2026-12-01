import type { Censoring } from '@/lib/api/endpoints/samples';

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

/** A censored result reads as its bound behind the sign, `< 10.04`. */
export function formatAssayValue(
  value: number | null | undefined,
  censoring?: Censoring | null
): string {
  const formatted = formatMeasurementValue(value);
  if (censoring == null || formatted === NO_VALUE) return formatted;
  switch (censoring) {
    case 'left':
      return `< ${formatted}`;
    case 'right':
      return `> ${formatted}`;
    default:
      return NO_VALUE;
  }
}

/** A table column's value at the column's shared decimals, so the points line up. */
export function formatColumnValue(value: number | null | undefined, decimals: number): string {
  const text = formatMeasurementValue(value);
  // Outside the decimal band the value is in exponent notation, and re-expanding it would
  // print a screenful of zeros.
  if (text === NO_VALUE || text.includes('e')) return text;
  return Number(text).toFixed(decimals);
}

export function formatMeasurement(
  value: number | null | undefined,
  unit?: string | null,
  censoring?: Censoring | null
): string {
  const formatted = formatAssayValue(value, censoring);
  if (formatted === NO_VALUE || !unit) return formatted;
  return `${formatted} ${unit}`;
}

/** Always one decimal so `186 h` and `186.5 h` cannot appear side by side. */
export function formatElapsedHours(hours: number | null | undefined): string {
  if (hours == null || !Number.isFinite(hours)) return NO_VALUE;
  return `${hours.toFixed(1)} h`;
}
