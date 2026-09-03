import {
  MAX_SUMMARY_COLUMNS,
  type RunSummaryAggregation,
  RunSummaryAggregationSchema,
} from '@/lib/validation/runs.schema';
import { logError } from '@/lib/error-utils';
import { numericExtent } from '@/lib/numeric-extent';

export interface MetricColumn {
  code: string;
  aggregation: RunSummaryAggregation;
}

export const METRIC_COLUMNS_STORAGE_KEY = 'runs_metric_columns';

export const METRIC_COLUMNS_PARAM = 'column';

export function metricColumnKey(column: MetricColumn): string {
  return `${column.code}:${column.aggregation}`;
}

// A malformed value degrades to fewer columns rather than a 422 that replaces the whole
// list with an error card (#470).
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
    // An empty set is stored as no entry, not as `[]`.
    if (columns.length === 0) {
      localStorage.removeItem(METRIC_COLUMNS_STORAGE_KEY);
      return;
    }
    localStorage.setItem(METRIC_COLUMNS_STORAGE_KEY, JSON.stringify(serialiseMetricColumns(columns)));
  } catch (error) {
    logError(error, { operation: 'storeMetricColumns' });
  }
}

export const AGGREGATION_LABEL: Record<RunSummaryAggregation, string> = {
  last: 'last',
  mean: 'mean',
  min: 'min',
  max: 'max',
};

const MAX_DECIMALS = 4;

const SIGNIFICANT_FIGURES = 4;

function decimalsIn(value: number): number {
  const text = String(value);
  const point = text.indexOf('.');
  // Exponent notation carries no decimals a column can align on.
  if (point < 0 || text.includes('e')) return 0;
  return text.length - point - 1;
}

export function decimalsForColumn(values: readonly number[]): number {
  const finite = values.filter((value) => Number.isFinite(value));
  const decimals = numericExtent(finite.map(decimalsIn));
  const magnitudes = numericExtent(finite.map((value) => Math.abs(value)));
  if (!decimals || !magnitudes) return 2;
  const carried = decimals[1];
  const largest = magnitudes[1];
  // Significant figures go to the integer part first: 24.6 leaves three decimals, 1104.2 none.
  const integerDigits = largest === 0 ? 1 : Math.max(Math.floor(Math.log10(largest)) + 1, 1);
  const allowed = Math.max(SIGNIFICANT_FIGURES - integerDigits, 0);
  return Math.min(carried, allowed, MAX_DECIMALS);
}
