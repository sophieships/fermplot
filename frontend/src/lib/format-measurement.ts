/**
 * Precision policy for a plotted value (rule 3 of `lib/chart-rules.ts`).
 *
 * One rule for every tooltip, axis-adjacent readout and table cell that shows a
 * measurement: at most four significant figures, no trailing zeros, and plain
 * decimal notation across the range process data actually lives in. The
 * alternative that shipped was ECharts' own default -- a raw float, so a DO
 * reading printed as `18.420000000000002 ` with no unit at all.
 */

/** Four, the number of figures a process instrument's reading is worth showing. */
const SIGNIFICANT_FIGURES = 4;

/**
 * The decimal band. Below `1e-3` and at or above `1e6` a plain decimal is a
 * screenful of zeros, and exponent notation is the honest form; inside it,
 * exponent notation is the unreadable one.
 */
const DECIMAL_MIN = 1e-3;
const DECIMAL_MAX = 1e6;

/** What a missing or non-finite value prints as, matching the tables' `--`. */
export const NO_VALUE = '--';

/**
 * Strip the zeros `toExponential` pads the mantissa with, keeping one decimal.
 *
 * `1.0e7` rather than `1e7`: at this magnitude the decimal is what says the
 * figure was rounded to four places rather than measured as a round number.
 */
function trimMantissa(mantissa: string): string {
  if (!mantissa.includes('.')) return `${mantissa}.0`;
  const trimmed = mantissa.replace(/0+$/, '');
  return trimmed.endsWith('.') ? `${trimmed}0` : trimmed;
}

/** `e+7` -> `e7`, `e-04` -> `e-4`: the padding JS adds carries no information. */
function trimExponent(exponent: string): string {
  const sign = exponent.startsWith('-') ? '-' : '';
  const digits = exponent.replace(/^[+-]/, '').replace(/^0+(?=\d)/, '');
  return `e${sign}${digits}`;
}

/** The number alone, without its unit. Exported for axis labels, which have no room for one. */
export function formatMeasurementValue(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return NO_VALUE;
  if (value === 0) return '0';

  const magnitude = Math.abs(value);
  if (magnitude < DECIMAL_MIN || magnitude >= DECIMAL_MAX) {
    const [mantissa, exponent] = value.toExponential(SIGNIFICANT_FIGURES - 1).split('e');
    return `${trimMantissa(mantissa)}${trimExponent(exponent)}`;
  }

  // Round first, then let JS print it: inside the decimal band `String` never
  // reaches for exponent notation and drops the trailing zeros `toPrecision`
  // pads with, which is exactly the wanted output.
  return String(Number(value.toPrecision(SIGNIFICANT_FIGURES)));
}

/**
 * A measurement with its unit: `18.42 g/L`.
 *
 * The unit is appended verbatim -- `formatMetricLabel` (`lib/units.ts`) is what
 * decides how a unit is written; this only decides how the number is.
 */
export function formatMeasurement(value: number | null | undefined, unit?: string | null): string {
  const formatted = formatMeasurementValue(value);
  if (formatted === NO_VALUE || !unit) return formatted;
  return `${formatted} ${unit}`;
}

/**
 * Elapsed process time for a tooltip header: `t = 186.0 h`.
 *
 * Always one decimal, unlike {@link formatMeasurement}: the x axis of a run is
 * read as a duration, and `t = 186 h` next to `t = 186.5 h` in the next tooltip
 * reads as two different precisions of the same clock.
 */
export function formatElapsedHours(hours: number | null | undefined): string {
  if (hours == null || !Number.isFinite(hours)) return NO_VALUE;
  return `t = ${hours.toFixed(1)} h`;
}
