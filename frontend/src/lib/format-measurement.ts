import type { Censoring } from '@/lib/api/endpoints/samples';

// Four significant figures unless a comparison needs more.
const SIGNIFICANT_FIGURES = 4;
const ROUND_TRIP_FIGURES = 17;
// Every decimal of fifteen figures survives binary64; figures past it can be noise.
const NOISE_FREE_FIGURES = 15;

// Outside this band a plain decimal is a screenful of zeros, so exponent notation is used.
const DECIMAL_MIN = 1e-3;
const DECIMAL_MAX = 1e6;

export const NO_VALUE = '--';

/** Keep a decimal place on a rounded power of ten. */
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

function formatNumber(
  value: number | null | undefined,
  precision: number,
  padDecimal = false
): string {
  if (value == null || !Number.isFinite(value)) return NO_VALUE;
  if (value === 0) return '0';

  const magnitude = Math.abs(value);
  if (magnitude < DECIMAL_MIN || magnitude >= DECIMAL_MAX) {
    // Without an argument the digits are the fewest that read back as `value`.
    const digits = precision < ROUND_TRIP_FIGURES ? precision - 1 : undefined;
    const rounded = value.toExponential(digits);
    // Rounding the largest finite values up to four figures can produce infinity.
    const [mantissa, exponent] = (
      Number.isFinite(Number(rounded)) ? rounded : value.toExponential()
    ).split('e');
    return `${trimMantissa(mantissa)}${trimExponent(exponent)}`;
  }

  const rounded = value.toPrecision(precision);
  return padDecimal && !rounded.includes('e') ? rounded : String(Number(rounded));
}

export function formatMeasurementValue(value: number | null | undefined): string {
  return formatNumber(value, SIGNIFICANT_FIGURES);
}

export function formatMeasurementBounds(lower: number | null, upper: number | null) {
  let precision = SIGNIFICANT_FIGURES;
  const formatted = () =>
    [lower, upper].map((bound) => (bound === null ? null : formatNumber(bound, precision, true)));
  let labels = formatted();
  while (lower !== upper && labels[0] === labels[1] && precision < ROUND_TRIP_FIGURES) {
    precision += 1;
    labels = formatted();
  }
  return labels;
}

/** Print enough of each axis tick to distinguish adjacent labels. */
export function formatTickValue(value: number, interval?: number): string {
  // ECharts adds the interval repeatedly. Drop accumulated noise below a thousandth of a step.
  const digits =
    interval && value
      ? Math.max(SIGNIFICANT_FIGURES, Math.ceil(Math.log10(Math.abs(value) / interval)) + 3)
      : NOISE_FREE_FIGURES;
  return formatNumber(value, Math.min(digits, NOISE_FREE_FIGURES));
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

export function formatElapsedHours(hours: number | null | undefined, decimals = 1): string {
  if (hours == null || !Number.isFinite(hours)) return NO_VALUE;
  return `${hours.toFixed(decimals)} h`;
}
