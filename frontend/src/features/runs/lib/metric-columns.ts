import {
  MAX_SUMMARY_COLUMNS,
  type RunSummaryAggregation,
  RunSummaryAggregationSchema,
} from '@/lib/validation/runs.schema';
import { logError } from '@/lib/error-utils';
import { numericExtent } from '@/lib/numeric-extent';

/**
 * The metric columns a reader has added, and how they survive a reload.
 *
 * Identity is the metric code plus the aggregation (`docs/contracts/metric-identity.md`),
 * because "Titer last" and "Titer max" are two different columns of the same metric.
 */
export interface MetricColumn {
  code: string;
  aggregation: RunSummaryAggregation;
}

/** Where a reader's column set lives between visits, when the URL does not carry one. */
export const METRIC_COLUMNS_STORAGE_KEY = 'runs_metric_columns';

/** The URL parameter, repeated once per column: `?column=titer:last&column=vcd:max`. */
export const METRIC_COLUMNS_PARAM = 'column';

export function metricColumnKey(column: MetricColumn): string {
  return `${column.code}:${column.aggregation}`;
}

/**
 * Parse `code:aggregation` pairs, dropping anything malformed.
 *
 * A hand-edited or stale value degrades to fewer columns rather than to a 422 that would
 * replace the whole list with an error card -- the trap `experiment_id` fell into (#470).
 */
export function parseMetricColumns(values: readonly string[]): MetricColumn[] {
  const columns: MetricColumn[] = [];
  const seen = new Set<string>();
  for (const value of values) {
    const separator = value.lastIndexOf(':');
    if (separator <= 0) continue;
    const code = value.slice(0, separator).trim();
    const aggregation = RunSummaryAggregationSchema.safeParse(value.slice(separator + 1));
    if (!code || !aggregation.success) continue;
    const column = { code, aggregation: aggregation.data };
    const key = metricColumnKey(column);
    if (seen.has(key)) continue;
    seen.add(key);
    columns.push(column);
    if (columns.length === MAX_SUMMARY_COLUMNS) break;
  }
  return columns;
}

export function serialiseMetricColumns(columns: readonly MetricColumn[]): string[] {
  return columns.map(metricColumnKey);
}

/** The stored column set, or none. A corrupt entry is dropped rather than thrown. */
export function readStoredMetricColumns(): MetricColumn[] {
  if (typeof window === 'undefined') return [];
  try {
    const raw = localStorage.getItem(METRIC_COLUMNS_STORAGE_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    return Array.isArray(parsed) ? parseMetricColumns(parsed.filter((v) => typeof v === 'string')) : [];
  } catch (error) {
    logError(error, { operation: 'readStoredMetricColumns' });
    return [];
  }
}

export function storeMetricColumns(columns: readonly MetricColumn[]): void {
  try {
    // An empty set is stored as no entry at all, not as `[]`. A reader who takes their
    // last column away has said they want the plain list back, and a stored empty array
    // is indistinguishable from one on the next read anyway.
    if (columns.length === 0) {
      localStorage.removeItem(METRIC_COLUMNS_STORAGE_KEY);
      return;
    }
    localStorage.setItem(METRIC_COLUMNS_STORAGE_KEY, JSON.stringify(serialiseMetricColumns(columns)));
  } catch (error) {
    // A blocked or full localStorage is not a reason to refuse the column for this visit.
    logError(error, { operation: 'storeMetricColumns' });
  }
}

/** Human labels for the aggregation, second line of a metric column's header. */
export const AGGREGATION_LABEL: Record<RunSummaryAggregation, string> = {
  last: 'last',
  mean: 'mean',
  min: 'min',
  max: 'max',
};

/** The most decimals a column will print, whatever the data claims. */
const MAX_DECIMALS = 4;

/** Four, the number of figures a process instrument's reading is worth showing. */
const SIGNIFICANT_FIGURES = 4;

/** How many decimal places a number actually carries, from its shortest exact form. */
function decimalsIn(value: number): number {
  const text = String(value);
  const point = text.indexOf('.');
  // Exponent notation carries no decimals a column can align on.
  if (point < 0 || text.includes('e')) return 0;
  return text.length - point - 1;
}

/**
 * How many decimals a metric column shows.
 *
 * Two rules, and neither is a table of metric names: never print more precision than the
 * data carries, and never spend more than four significant figures on it
 * (`lib/format-measurement.ts`, the product's precision policy). That is what makes a
 * titer column read 14.82 / 4.02 and a VCD column read 24.6 / 4.1 without either metric
 * being named here -- the difference is in the figures the instruments recorded, which is
 * where it belongs. A third metric added tomorrow gets the same treatment.
 */
export function decimalsForColumn(values: readonly number[]): number {
  const finite = values.filter((value) => Number.isFinite(value));
  // `numericExtent`, not `Math.max(...)`: the spread passes every element as an argument,
  // and this codebase takes an extent one way (`lib/numeric-extent.ts`). Null from both
  // means there was no finite value, which is the two-decimal default.
  const decimals = numericExtent(finite.map(decimalsIn));
  const magnitudes = numericExtent(finite.map((value) => Math.abs(value)));
  if (!decimals || !magnitudes) return 2;
  const carried = decimals[1];
  const largest = magnitudes[1];
  // Significant figures are spent on the integer part first: 24.6 has room for three
  // decimals, 1104.2 for none.
  const integerDigits = largest === 0 ? 1 : Math.max(Math.floor(Math.log10(largest)) + 1, 1);
  const allowed = Math.max(SIGNIFICANT_FIGURES - integerDigits, 0);
  return Math.min(carried, allowed, MAX_DECIMALS);
}
