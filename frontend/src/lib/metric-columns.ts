import { decimalPlaces, formatColumnValue } from '@/lib/format-measurement';
import { numericExtent } from '@/lib/numeric-extent';
import { readStoredJson, removeStored, writeStoredJson } from '@/lib/storage';
import {
  type RunSummaryAggregation,
  RunSummaryAggregationSchema,
} from '@/lib/validation/run-summaries.schema';
import { MAX_SUMMARY_COLUMNS } from '@/lib/validation/runs.schema';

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
  const parsed = readStoredJson(METRIC_COLUMNS_STORAGE_KEY);
  return Array.isArray(parsed)
    ? parseMetricColumns(parsed.filter((v) => typeof v === 'string'))
    : [];
}

export function storeMetricColumns(columns: readonly MetricColumn[]): void {
  // An empty set is stored as no entry, not as `[]`.
  if (columns.length === 0) {
    removeStored(METRIC_COLUMNS_STORAGE_KEY);
    return;
  }
  writeStoredJson(METRIC_COLUMNS_STORAGE_KEY, serialiseMetricColumns(columns));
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

/** How a column prints `values`: their shared decimals, and the most any one of them needs. */
export function columnDecimals(values: readonly number[]) {
  const decimals = decimalsForColumn(values);
  const places = values.map((value) => decimalPlaces(formatColumnValue(value, decimals)));
  return { decimals, places: numericExtent(places)?.[1] ?? 0 };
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
