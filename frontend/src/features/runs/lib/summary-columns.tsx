import { createColumnHelper, type Row } from '@tanstack/react-table';
import { formatMeasurementValue, NO_VALUE } from '@/lib/format-measurement';
import { humanizeCode } from '@/lib/status';
import { formatUnitSymbol } from '@/lib/units';
import type { RunSummaryEntry, RunSummaryResponse } from '@/lib/validation/runs.schema';
import { RunQualityCell } from '../components/run-quality-cell';
import { RunSparkline } from '../components/run-sparkline';
import { AGGREGATION_LABEL, decimalsForColumn, type MetricColumn } from './metric-columns';
import { metricColumnKey } from './metric-columns';
import { metricColumnWidth } from './metric-column-width';
import { RunStatus } from '../types';
import type { GroupedRow } from './grouping';
import type { runsTableFeatures } from '../components/runs-table';

const helper = createColumnHelper<typeof runsTableFeatures, GroupedRow>();

type SummaryRow = Row<typeof runsTableFeatures, GroupedRow>;

/** The em dash a summary cell shows when it has no number. Never a bare `--`. */
const NO_SUMMARY = '—';

export interface SummaryColumnOptions {
  summary: RunSummaryResponse | undefined;
  byRun: ReadonlyMap<string, RunSummaryEntry>;
  loading: boolean;
  metricColumns: readonly MetricColumn[];
  /** Absent where a column set is not the reader's to change — then no header carries an ×. */
  onRemoveColumn?: (column: MetricColumn) => void;
  /**
   * Size the metric columns by measuring their headers, rather than by character count.
   * Only once the page's fonts are loaded — see `useMeasuredColumnWidths`.
   */
  measureWidths?: boolean;
}

/**
 * The columns that come from `GET /runs/summary`, in the two groups the table takes them.
 *
 * They are built outside the table so that the table itself stays about geometry,
 * selection and sort — and so a run list rendered without a summary (a test, a first
 * paint) simply has fewer columns rather than columns of placeholders.
 *
 * `runColumns` are quality and the trend, which sit among the run's own facts;
 * `metricTableColumns` are the reader's, which the spec puts after Duration.
 */
export function buildSummaryColumns(options: SummaryColumnOptions) {
  const { summary, byRun, loading, metricColumns, onRemoveColumn, measureWidths = false } = options;
  const headline = summary?.sparkline_metric;

  const quality = helper.display({
    id: 'quality',
    size: 172,
    meta: { width: 172 },
    header: () => 'Quality',
    cell: ({ row }: { row: SummaryRow }) => {
      const run = row.original.data;
      if (!run) return null;
      return (
        <RunQualityCell
          summary={byRun.get(run.id)}
          loading={loading}
          running={run.status === RunStatus.RUNNING}
        />
      );
    },
  });

  const trend = helper.display({
    id: 'trend',
    size: 80,
    meta: {
      width: 80,
      droppable: true,
      fullLabel: headline ? `${headline.name} trend` : undefined,
    },
    // The header names the metric the column actually drew, which the server resolved
    // once for the page. A column called "VCD trend" over a corpus with no cell counting
    // would be a lie told fifty times.
    header: () => (headline ? `${shortMetricName(headline.name)} trend` : 'Trend'),
    cell: ({ row }: { row: SummaryRow }) => {
      const run = row.original.data;
      if (!run) return null;
      return (
        <RunSparkline
          sparkline={byRun.get(run.id)?.sparkline}
          loading={loading}
          metricName={headline?.name}
          // The mark has no axis, so the unit only ever reaches a reader through its
          // accessible name.
          unit={formatUnitSymbol(headline?.unit ?? null)}
        />
      );
    },
  });

  const metrics = metricColumns.map((column) => {
    const resolved = summary?.columns.find(
      (entry) => entry.code === column.code && entry.aggregation === column.aggregation
    );
    // Decimals come from the figures on this page, not from a table of two metrics.
    const values = [...byRun.values()]
      .map((entry) => valueFor(entry, column))
      .filter((value): value is number => typeof value === 'number');
    const decimals = decimalsForColumn(values);
    const name = shortMetricName(resolved?.name ?? humanizeCode(column.code));
    const unit = formatUnitSymbol(resolved?.unit ?? null) ?? undefined;
    const aggregation = AGGREGATION_LABEL[column.aggregation];
    // Not a fixed width: `Titer g/L · last` and `VCD 10⁶ cells/mL · max` are the spec's
    // own examples and they differ by 68px, so the column is as wide as its header needs.
    const width = metricColumnWidth({ name, unit, aggregation }, { measure: measureWidths });
    return helper.display({
      id: `metric:${metricColumnKey(column)}`,
      size: width,
      meta: {
        width,
        align: 'right' as const,
        unit,
        aggregation,
        // The whole header in one line, the way the DS writes it — `Titer g/L · last` —
        // for the cell's `title` and the remove control's name. The short name, because
        // the reference's parenthesised unit would print twice beside the symbol.
        fullLabel: `${unit ? `${name} ${unit}` : name} · ${aggregation}`,
        onRemove: onRemoveColumn ? () => onRemoveColumn(column) : undefined,
      },
      header: () => name,
      cell: ({ row }: { row: SummaryRow }) => {
        const run = row.original.data;
        if (!run) return null;
        const entry = byRun.get(run.id);
        if (loading && !entry) {
          return <span className="bg-muted ml-auto block h-3 w-11 rounded" aria-hidden="true" />;
        }
        const value = entry ? valueFor(entry, column) : undefined;
        if (typeof value !== 'number') {
          return (
            <span
              className="text-muted-foreground"
              title={
                entry
                  ? `No ${resolved?.name ?? humanizeCode(column.code)} recorded for this run.`
                  : 'The run summary could not be read.'
              }
            >
              {NO_SUMMARY}
            </span>
          );
        }
        // Fixed decimals inside the product's four-significant-figure policy, so a column
        // of figures lines up rather than each cell choosing its own precision. Outside
        // the decimal band the policy has already reached for exponent notation, and
        // re-expanding it would print a screenful of zeros.
        const text = formatMeasurementValue(value);
        if (text === NO_VALUE) return NO_SUMMARY;
        return text.includes('e') ? text : Number(text).toFixed(decimals);
      },
    });
  });

  // Split, not one list: the spec's order is Select · Run · Status · Quality · Trend ·
  // Started · Duration · the reader's metric columns · Row actions, and the table splices
  // these in at two different points.
  return { runColumns: [quality, trend], metricTableColumns: metrics };
}

function valueFor(entry: RunSummaryEntry, column: MetricColumn): number | null | undefined {
  return entry.metrics.find(
    (metric) => metric.code === column.code && metric.aggregation === column.aggregation
  )?.value;
}

/**
 * A metric's name, short enough for a 120px header.
 *
 * The summary answers with the reference's display name; until it does — an empty page,
 * a first paint — the header humanises the code rather than printing `glucose_delivered`
 * at the reader, which is the same rule every other surface follows.
 *
 * The reference's display names run to `Product Concentration (g/L)`; the column already
 * prints the unit on its own line, so the parenthesis is redundant and the header only has
 * room for the noun.
 */
function shortMetricName(name: string): string {
  return name.replace(/\s*\([^()]*\)\s*$/, '').trim() || name;
}
