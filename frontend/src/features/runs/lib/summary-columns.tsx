import { createColumnHelper, type Row } from '@tanstack/react-table';
import { ColumnValue } from '@/components/column-value';
import type { RunSummaryEntry, RunSummaryResponse } from '@/lib/api/endpoints/runs';
import { formatColumnValue, NO_VALUE } from '@/lib/format-measurement';
import {
  AGGREGATION_LABEL,
  columnDecimals,
  type MetricColumn,
  metricColumnKey,
} from '@/lib/metric-columns';
import { RunStatus } from '@/lib/run-status';
import { humanizeCode } from '@/lib/status';
import { formatUnitSymbol } from '@/lib/units';
import { RunQualityCell } from '../components/run-quality-cell';
import { RunSparkline } from '../components/run-sparkline';
import type { runsTableFeatures } from '../components/runs-table';
import type { GroupedRow } from './grouping';
import { metricColumnWidth } from './metric-column-width';
import { summaryUnavailableLabel } from './summary-availability';

const helper = createColumnHelper<typeof runsTableFeatures, GroupedRow>();

type SummaryRow = Row<typeof runsTableFeatures, GroupedRow>;

const NO_SUMMARY = '—';

export interface SummaryColumnOptions {
  summary: RunSummaryResponse | undefined;
  byRun: ReadonlyMap<string, RunSummaryEntry>;
  loading: boolean;
  metricColumns: readonly MetricColumn[];
  onRemoveColumn?: (column: MetricColumn) => void;
  measureWidths?: boolean;
}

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
    header: () => (headline ? `${shortMetricName(headline.name)} trend` : 'Trend'),
    cell: ({ row }: { row: SummaryRow }) => {
      const run = row.original.data;
      if (!run) return null;
      return (
        <RunSparkline
          sparkline={byRun.get(run.id)?.sparkline}
          seriesCount={byRun.get(run.id)?.sparkline_series_count ?? 0}
          unavailableReason={byRun.get(run.id)?.sparkline_unavailable_reason ?? null}
          loading={loading}
          metricName={headline?.name}
          unit={formatUnitSymbol(headline?.unit ?? null)}
        />
      );
    },
  });

  const operationMode = helper.display({
    id: 'operation_mode',
    size: 128,
    meta: { width: 128 },
    header: () => 'Operation mode',
    cell: ({ row }) => row.original.data?.operationMode ?? NO_SUMMARY,
  });

  const metrics = metricColumns.map((column) => {
    const resolved = summary?.columns.find(
      (entry) => entry.code === column.code && entry.aggregation === column.aggregation
    );
    const values = [...byRun.values()]
      .map((entry) => valueFor(entry, column))
      .filter((value): value is number => typeof value === 'number');
    const { decimals, places } = columnDecimals(values);
    const name = shortMetricName(resolved?.name ?? humanizeCode(column.code));
    const unit = formatUnitSymbol(resolved?.unit ?? null) ?? undefined;
    const aggregation = AGGREGATION_LABEL[column.aggregation];
    const width = metricColumnWidth({ name, unit, aggregation }, { measure: measureWidths });
    return helper.display({
      id: `metric:${metricColumnKey(column)}`,
      size: width,
      meta: {
        width,
        align: 'right' as const,
        unit,
        aggregation,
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
        const metric = entry?.metrics.find(
          (item) => item.code === column.code && item.aggregation === column.aggregation
        );
        if (metric?.unavailable_reason) {
          const label = `${summaryUnavailableLabel(metric.unavailable_reason, metric.series_count)}${metric.excluded_observation_count ? ` ${metric.excluded_observation_count} observations withheld by eligibility.` : ''}`;
          return (
            <span className="text-xs text-muted-foreground" title={label} aria-label={label}>
              {metric.unavailable_reason === 'multiple_series'
                ? `${metric.series_count} series`
                : 'Withheld'}
            </span>
          );
        }
        if (metric?.tie_count && metric.tie_count > 1) {
          const label = `${metric.tie_count} readings share the final time.`;
          return (
            <span className="text-xs text-muted-foreground" title={label} aria-label={label}>
              {metric.tie_count} tied
            </span>
          );
        }
        const value = entry ? valueFor(entry, column) : undefined;
        if (value === null && column.aggregation === 'last' && metric?.skipped_readings) {
          return (
            <span className="text-muted-foreground text-xs">
              Last reading missing · {metric.skipped_readings} skipped
            </span>
          );
        }
        if (typeof value !== 'number') {
          return (
            <span
              className="text-muted-foreground"
              title={
                entry
                  ? `No ${resolved?.name ?? humanizeCode(column.code)} recorded for this run.`
                  : // eslint-disable-next-line no-restricted-syntax -- a per-cell tooltip; the runs page shows the summary LoadError.
                    'The run summary could not be read.'
              }
            >
              {NO_SUMMARY}
            </span>
          );
        }
        const text = formatColumnValue(value, decimals);
        if (text === NO_VALUE) return NO_SUMMARY;
        return (
          <>
            <ColumnValue text={text} places={places} />
            {metric?.skipped_readings ? (
              <span className="text-muted-foreground block text-xs">
                {metric.skipped_readings} skipped
              </span>
            ) : null}
          </>
        );
      },
    });
  });

  return { runColumns: [quality, trend, operationMode], metricTableColumns: metrics };
}

function valueFor(entry: RunSummaryEntry, column: MetricColumn): number | null | undefined {
  const metric = entry.metrics.find(
    (item) => item.code === column.code && item.aggregation === column.aggregation
  );
  return metric?.unavailable_reason ? null : metric?.value;
}

function shortMetricName(name: string): string {
  return name.replace(/\s*\([^()]*\)\s*$/, '').trim() || name;
}
