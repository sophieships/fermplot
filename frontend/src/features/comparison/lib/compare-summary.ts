import { numericExtent } from '@/lib/numeric-extent';
import { formatUnitSymbol } from '@/lib/units';

/**
 * The cohort summary's aggregation columns (#569).
 *
 * A column is a metric *and* a way of reducing it — "Titer g/L · last" is one question,
 * "Titer g/L · max" is another, and the July reference's `Titer [g/L] (Last)` spelt both
 * of them as chrome. The header is metric · mono unit · aggregation, the same naming the
 * add-column picker and the Runs list use, so a reader learns it once.
 */

export const COMPARE_AGGREGATIONS = ['last', 'max', 'min', 'mean', 'at_t'] as const;
export type CompareAggregation = (typeof COMPARE_AGGREGATIONS)[number];

export const AGGREGATION_LABEL: Record<CompareAggregation, string> = {
  last: 'last',
  max: 'max',
  min: 'min',
  mean: 'mean',
  at_t: 'at t',
};

export interface CompareColumn {
  metricCode: string;
  aggregation: CompareAggregation;
  /** Elapsed hours the `at t` column reads, ignored by every other aggregation. */
  atHours?: number;
}

/** A sample as the summary reads it: one time, one value. */
export interface CompareSample {
  hours: number;
  value: number | null;
}

/**
 * The aggregation's value, or null when the series cannot answer it.
 *
 * Nulls are gaps, not zeroes, and are skipped rather than counted: a mean over a series
 * with a two-hour outage would otherwise be pulled toward zero by hours that were never
 * measured. `at t` takes the nearest recorded sample rather than interpolating — rule 1
 * forbids inventing a reading between two the instrument took.
 */
export function aggregateSamples(
  samples: readonly CompareSample[],
  column: CompareColumn
): number | null {
  const values: number[] = [];
  for (const sample of samples) {
    if (sample.value !== null && Number.isFinite(sample.value)) values.push(sample.value);
  }
  if (values.length === 0) return null;

  switch (column.aggregation) {
    case 'last':
      return values[values.length - 1];
    case 'max':
    case 'min': {
      // Not `Math.max(...values)`: the spread passes every reading as an *argument*, and a
      // long run logged at ten-second resolution clears the engine's argument cap — the
      // throw `numericExtent` exists to avoid, here over a whole cohort's series.
      const extent = numericExtent(values);
      if (!extent) return null;
      return column.aggregation === 'max' ? extent[1] : extent[0];
    }
    case 'mean':
      return values.reduce((total, value) => total + value, 0) / values.length;
    case 'at_t': {
      const at = column.atHours ?? 0;
      let best: CompareSample | null = null;
      let bestDistance = Number.POSITIVE_INFINITY;
      for (const sample of samples) {
        if (sample.value === null || !Number.isFinite(sample.value)) continue;
        const distance = Math.abs(sample.hours - at);
        if (distance < bestDistance) {
          best = sample;
          bestDistance = distance;
        }
      }
      return best?.value ?? null;
    }
  }
}

export interface ColumnHeaderParts {
  /** The metric's name, in the UI face. */
  name: string;
  /** Its unit, in mono — or null for a metric that has none by nature. */
  unit: string | null;
  /** How the column reduces the series: `· last`. */
  aggregation: string;
}

/** `Titer` · `g/L` · `· last` — never `Titer [g/L] (Last)`. */
export function columnHeaderParts(
  metricName: string,
  unit: string | null,
  column: CompareColumn
): ColumnHeaderParts {
  const label = AGGREGATION_LABEL[column.aggregation];
  return {
    name: metricName,
    unit: formatUnitSymbol(unit),
    aggregation:
      column.aggregation === 'at_t' && column.atHours !== undefined
        ? `· at t ${Math.round(column.atHours)} h`
        : `· ${label}`,
  };
}

/** The whole header as one string, for an `aria-label` and for a test. */
export function columnHeaderText(
  metricName: string,
  unit: string | null,
  column: CompareColumn
): string {
  const parts = columnHeaderParts(metricName, unit, column);
  return [parts.name, parts.unit, parts.aggregation].filter(Boolean).join(' ');
}

/** A column's identity in the table and in the URL. */
export function columnKey(column: CompareColumn): string {
  return column.aggregation === 'at_t'
    ? `${column.metricCode}:at_t:${Math.round(column.atHours ?? 0)}`
    : `${column.metricCode}:${column.aggregation}`;
}

/**
 * The columns named in `?cols=`.
 *
 * `code:aggregation`, comma separated, with `at t` carrying its hour —
 * `product_concentration:last,od_600:max,ph:at_t:186`. Unparseable entries are dropped
 * rather than failing the page: a hand-edited or stale URL loses a column, not the table.
 */
export function parseCompareColumns(value: string | null): CompareColumn[] {
  if (!value) return [];
  const columns: CompareColumn[] = [];
  for (const entry of value.split(',')) {
    const [metricCode, aggregation, hours] = entry.split(':');
    if (!metricCode) continue;
    const known = COMPARE_AGGREGATIONS.find((candidate) => candidate === aggregation);
    if (!known) continue;
    const atHours = Number(hours);
    columns.push({
      metricCode,
      aggregation: known,
      ...(known === 'at_t' && Number.isFinite(atHours) ? { atHours } : {}),
    });
  }
  // De-duplicated on the same key the table renders under, so one column cannot be added
  // twice by a link that names it twice.
  const seen = new Set<string>();
  return columns.filter((column) => {
    const key = columnKey(column);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

export function serializeCompareColumns(columns: readonly CompareColumn[]): string {
  return columns.map(columnKey).join(',');
}

/** How many aggregation columns a cohort summary opens with, when the URL names none. */
export const DEFAULT_SUMMARY_COLUMNS = 3;

/** The opening columns: the first few plotted metrics, each read at its last value. */
export function defaultSummaryColumns(metricCodes: readonly string[]): CompareColumn[] {
  return metricCodes.slice(0, DEFAULT_SUMMARY_COLUMNS).map((metricCode) => ({
    metricCode,
    aggregation: 'last' as const,
  }));
}
