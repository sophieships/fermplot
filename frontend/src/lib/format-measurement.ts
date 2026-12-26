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

  const digits = value.toPrecision(precision);
  // Rounding the largest finite values up to four figures can produce infinity.
  const rounded = Number.isFinite(Number(digits)) ? Number(digits) : value;
  const magnitude = Math.abs(value);
  // The sixteen figures of 9.94e-7 are 9.939999999999999e-7, which reads as less than it. Only the
  // shortest text of the rounded number has the order that comparing numbers finds.
  if (magnitude < DECIMAL_MIN || magnitude >= DECIMAL_MAX) {
    const [mantissa, exponent] = rounded.toExponential().split('e');
    return `${trimMantissa(mantissa)}${trimExponent(exponent)}`;
  }
  const padded = padDecimal && precision <= NOISE_FREE_FIGURES && !digits.includes('e');
  return padded ? digits : String(rounded);
}

export function formatMeasurementValue(value: number | null | undefined): string {
  return formatNumber(value, SIGNIFICANT_FIGURES);
}

export function formatMeasurementBounds(lower: number | null, upper: number | null) {
  let precision = SIGNIFICANT_FIGURES;
  const formatted = () =>
    [lower, upper].map((bound) => (bound === null ? null : formatNumber(bound, precision, true)));
  let labels = formatted();
  // Compared as numbers: `1.0e-3` and `0.001000` are one bound in two notations.
  while (
    lower !== null &&
    upper !== null &&
    lower !== upper &&
    Number(labels[0]) === Number(labels[1]) &&
    precision < ROUND_TRIP_FIGURES
  ) {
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

/**
 * A table column's value at the column's shared decimals, or at the decimal of its first figure
 * when that is smaller, so it never prints as 0. Decimals past four significant figures are left
 * off, since zeros there would claim lost precision; `ColumnValue` lines the points up instead.
 */
export function formatColumnValue(value: number | null | undefined, decimals: number): string {
  const text = formatMeasurementValue(value);
  // Outside the decimal band the value is in exponent notation, and re-expanding it would
  // print a screenful of zeros.
  if (value == null || text === NO_VALUE || text.includes('e')) return text;
  const exponent = Number(Number(text).toExponential().split('e')[1]);
  const covered = SIGNIFICANT_FIGURES - 1 - exponent;
  return covered < 0 ? text : value.toFixed(Math.min(Math.max(decimals, -exponent), covered));
}

export function decimalPlaces(text: string): number {
  return text.includes('e') ? 0 : (text.split('.')[1]?.length ?? 0);
}

function withUnit(text: string, unit?: string | null): string {
  return text === NO_VALUE || !unit ? text : `${text} ${unit}`;
}

export function formatMeasurement(
  value: number | null | undefined,
  unit?: string | null,
  censoring?: Censoring | null
): string {
  return withUnit(formatAssayValue(value, censoring), unit);
}

/** Numbers a reader compares and the result that must survive printing. */
export interface PrintedComparison {
  values: readonly number[];
  compare: (...values: number[]) => number;
  /** The result decided on unrounded values, which `values` can fail to reproduce. */
  decided?: number;
}

/** Whether the printed numbers compare as the stored ones do, or as already decided. */
export function printsComparison(
  print: (value: number) => string,
  { values, compare, decided = compare(...values) }: PrintedComparison
): boolean {
  return compare(...values.map((value) => Number(print(value)))) === decided;
}

function isPrintable(comparison: PrintedComparison): boolean {
  if (comparison.decided === undefined) return true;
  for (let precision = SIGNIFICANT_FIGURES; precision <= ROUND_TRIP_FIGURES; precision += 1) {
    if (printsComparison((value) => formatNumber(value, precision), comparison)) return true;
  }
  return false;
}

type OrderOptions = {
  order?: (left: number, right: number) => number;
};

/** Keep values printed together in the order used to compare them. */
export function orderComparisons(
  values: readonly (number | null | undefined)[],
  { order = (left, right) => left - right }: OrderOptions = {}
): PrintedComparison[] {
  const ordered = values.filter((value) => value != null).sort(order);
  const steps = (items: readonly number[]) =>
    ordered.slice(1).map((_, index) => Math.sign(order(items[index + 1], items[index])));
  const stored = steps(ordered);
  return [
    {
      values: ordered,
      compare: (...printed) => steps(printed).filter((step, i) => step === stored[i]).length,
    },
  ];
}

/**
 * `ordinary` text with figures added only where rounding would change a comparison. The last
 * resort is the shortest text that reads back as the stored value. A decision that no precision
 * can show adds no figures; `printsComparison` finds it.
 */
export function comparisonFormatter(
  comparisons: readonly PrintedComparison[],
  ordinary: (value: number | null | undefined) => string = formatMeasurementValue
) {
  const figures = new Map<number, number>();
  const print = (value: number | null | undefined) => {
    const precision = value == null ? undefined : figures.get(value);
    return precision === undefined ? ordinary(value) : formatNumber(value, precision);
  };
  const contradicted = (comparison: PrintedComparison) =>
    comparison.values.some((value) => (figures.get(value) ?? 0) < ROUND_TRIP_FIGURES) &&
    !printsComparison(print, comparison);
  const printable = comparisons.filter(isPrintable);

  let settled = false;
  while (!settled) {
    settled = true;
    for (const comparison of printable) {
      while (contradicted(comparison)) {
        settled = false;
        const current = comparison.values.map(
          (value) => figures.get(value) ?? SIGNIFICANT_FIGURES - 1
        );
        const most = Math.max(...current);
        const next = current.every((precision) => precision === most) ? most + 1 : most;
        for (const value of comparison.values) {
          figures.set(value, Math.min(ROUND_TRIP_FIGURES, next));
        }
      }
    }
  }
  return (value: number | null | undefined, unit?: string | null) => withUnit(print(value), unit);
}

export type MeasurementFormatter = ReturnType<typeof comparisonFormatter>;

export function formatElapsedHours(hours: number | null | undefined, decimals = 1): string {
  if (hours == null || !Number.isFinite(hours)) return NO_VALUE;
  return `${hours.toFixed(decimals)} h`;
}
