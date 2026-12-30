import { IconArrowDown, IconArrowsSort, IconArrowUp, IconX } from '@tabler/icons-react';
import {
  columnPinningFeature,
  columnVisibilityFeature,
  createColumnHelper,
  createSortedRowModel,
  metaHelper,
  rowSortingFeature,
  type SortingState,
  sortFn_alphanumeric,
  tableFeatures,
  useTable,
} from '@tanstack/react-table';
import {
  type RefObject,
  useCallback,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { LineSample } from '@/components/charts/line-sample';
import { ColumnValue } from '@/components/column-value';
import { StatusBadge } from '@/components/ui/badge';
import type { CohortPanel } from '@/features/comparison/lib/compare-cohort';
import {
  type CompareColumn,
  columnHeaderText,
  columnKey,
  plottedUnits,
  type SummaryValue,
  summaryColumnFormat,
} from '@/features/comparison/lib/compare-summary';
import type { RunComparisonResponse, RunSummary } from '@/lib/api/endpoints/runs';
import { formatColumnValue, formatElapsedHours } from '@/lib/format-measurement';
import { formatCount } from '@/lib/format-number';
import { formatDuration } from '@/lib/run-utils';
import { formatUnitSymbol } from '@/lib/units';
import { AddColumnPopover } from './add-column-popover';
import type { CohortRun } from './cohort-strip';

interface SummaryColumnMeta {
  align?: 'right';
  onRemove?: () => void;
}

const features = tableFeatures({
  rowSortingFeature,
  columnPinningFeature,
  columnVisibilityFeature,
  columnMeta: metaHelper<SummaryColumnMeta>(),
  sortFns: { alphanumeric: sortFn_alphanumeric },
  // The sorted row model belongs on the feature set, not on `useTable`.
  sortedRowModel: createSortedRowModel(),
});

interface SummaryCell extends SummaryValue {
  note: string | null;
  atTime?: AtTimeResult;
}

type ComparisonTimeResult = NonNullable<RunComparisonResponse['at_time_results']>[number];
type AtTimeResult = Extract<ComparisonTimeResult, { run_id: string }>;

function emptyCellNote({ reason, series_count, tie_count }: AtTimeResult): string | null {
  switch (reason) {
    case 'missing_anchor':
      return 'No anchor event';
    case 'missing_absolute_timestamps':
      return 'No timestamp';
    case 'missing_relative_time':
      return 'No elapsed time';
    case 'multiple_series':
      return `${series_count} series · withheld`;
    case 'no_value':
      return 'No usable value';
    case 'out_of_tolerance':
      return 'Nearest value too far';
    case 'tie':
      return `${tie_count} tied`;
    case null:
      return null;
  }
}

interface SummaryRow {
  run: CohortRun;
  summary: RunSummary | undefined;
  durationHours: number | null;
  rawPoints: number;
  cells: Record<string, SummaryCell>;
}

const helper = createColumnHelper<typeof features, SummaryRow>();

function varies<T>(rows: readonly SummaryRow[], read: (row: SummaryRow) => T): boolean {
  return rows.length < 2 || new Set(rows.map(read)).size > 1;
}

function useOverflowsEnd(ref: RefObject<HTMLElement | null>): [boolean, () => void] {
  const [overflows, setOverflows] = useState(false);
  const measure = useCallback(() => {
    const element = ref.current;
    if (element) setOverflows(element.scrollLeft + element.clientWidth < element.scrollWidth - 1);
  }, [ref]);
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return;
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    if (element.firstElementChild) observer.observe(element.firstElementChild);
    return () => observer.disconnect();
  }, [ref, measure]);
  return [overflows, measure];
}

interface CohortSummaryTableProps {
  cohort: readonly CohortRun[];
  runsById: ReadonlyMap<string, RunSummary>;
  panels: readonly CohortPanel[];
  metricOptions: readonly { code: string; name: string; unit: string | null }[];
  plottedMetrics: CohortSummaryTableProps['metricOptions'];
  atTimeResults?: readonly ComparisonTimeResult[];
  anchorEvent?: string | null;
  loading?: boolean;
  columns: readonly CompareColumn[];
  onColumnsChange: (columns: readonly CompareColumn[]) => void;
  slotColor: (slot: number) => string;
  failedRunIds: ReadonlySet<string>;
  seriesCounts: ReadonlyMap<string, number>;
}

export function CohortSummaryTable({
  cohort,
  runsById,
  panels,
  metricOptions,
  plottedMetrics,
  atTimeResults,
  anchorEvent = null,
  loading,
  columns,
  onColumnsChange,
  slotColor,
  failedRunIds,
  seriesCounts,
}: CohortSummaryTableProps) {
  const [sorting, setSorting] = useState<SortingState>([]);
  const headingId = useId();
  const scrollerRef = useRef<HTMLDivElement>(null);
  const [overflowsEnd, measureOverflow] = useOverflowsEnd(scrollerRef);

  const panelByCode = useMemo(() => new Map(panels.map((panel) => [panel.code, panel])), [panels]);
  const unitsByMetric = useMemo(() => plottedUnits(panels), [panels]);
  const atTimeByCell = useMemo(
    () =>
      new Map(
        atTimeResults
          ?.filter((result) => 'run_id' in result)
          .map((result) => [
            JSON.stringify([result.run_id, result.metric_code, result.requested_hours]),
            result,
          ])
      ),
    [atTimeResults]
  );

  const data: SummaryRow[] = useMemo(
    () =>
      cohort.map((run) => {
        const cells: Record<string, SummaryCell> = {};
        for (const column of columns) {
          if (column.aggregation === 'at_t') {
            const canRead = plottedMetrics.some((metric) => metric.code === column.metricCode);
            const cellKey = JSON.stringify([run.id, column.metricCode, column.atHours ?? 0]);
            const atTime = canRead ? atTimeByCell.get(cellKey) : undefined;
            const value = atTime?.value ?? null;
            const symbol = formatUnitSymbol(atTime?.unit);
            // Strict units leave a run off every panel, and its value out of the table.
            if (value !== null && unitsByMetric.get(column.metricCode)?.has(symbol) === false) {
              cells[columnKey(column)] = { value: null, note: symbol ?? 'no unit' };
              continue;
            }
            let note: string | null = 'not plotted';
            if (atTime) note = emptyCellNote(atTime);
            else if (canRead) note = loading ? 'Loading…' : 'Unavailable';
            cells[columnKey(column)] = { value, unit: atTime?.unit, note, atTime };
            continue;
          }
          if (!plottedMetrics.some((metric) => metric.code === column.metricCode)) {
            cells[columnKey(column)] = { value: null, note: 'not plotted' };
            continue;
          }
          const panel = panelByCode.get(column.metricCode);
          const matches = panels
            .filter((entry) => entry.metricCode === column.metricCode)
            .flatMap((entry) => entry.series.filter((series) => series.runId === run.id));
          const count = seriesCounts.get(JSON.stringify([run.id, column.metricCode])) ?? 0;
          const series = matches.length === 1 ? matches[0] : undefined;
          if (failedRunIds.has(run.id)) {
            cells[columnKey(column)] = { value: null, note: 'not loaded' };
          } else if (count > 1) {
            cells[columnKey(column)] = { value: null, note: `${count} series · withheld` };
          } else if (!series || count !== 1) {
            const excluded = panel?.excluded.find((entry) => entry.runId === run.id);
            cells[columnKey(column)] = {
              value: null,
              note: excluded ? (formatUnitSymbol(excluded.unit) ?? 'no unit') : 'no series',
            };
          } else {
            const ties = series.summary?.last_tie_count ?? 0;
            cells[columnKey(column)] = {
              value: series.summary?.[column.aggregation] ?? null,
              unit: series.unit,
              note: column.aggregation === 'last' && ties > 1 ? `${ties} tied` : null,
            };
          }
        }
        const summary = runsById.get(run.id);
        return {
          run,
          summary,
          durationHours: summary?.duration_hours ?? null,
          rawPoints: panels.reduce((total, panel) => {
            return (
              total +
              panel.series
                .filter((entry) => entry.runId === run.id)
                .reduce((sum, entry) => sum + entry.originalPointCount, 0)
            );
          }, 0),
          cells,
        };
      }),
    [
      cohort,
      runsById,
      columns,
      plottedMetrics,
      atTimeByCell,
      unitsByMetric,
      loading,
      panelByCode,
      panels,
      failedRunIds,
      seriesCounts,
    ]
  );

  const tableColumns = useMemo(
    () =>
      helper.columns([
        helper.accessor((row) => row.run.name, {
          id: 'run',
          header: 'Run',
          cell: ({ row }) => (
            <span className="flex items-center gap-2 whitespace-nowrap">
              <LineSample
                color={
                  row.original.run.failed
                    ? 'var(--muted-foreground)'
                    : slotColor(row.original.run.slot)
                }
                dash={row.original.run.dash}
              />
              <span className="font-medium">{row.original.run.name}</span>
              {row.original.summary && row.original.summary.status !== 'completed' && (
                <StatusBadge status={row.original.summary.status} />
              )}
            </span>
          ),
        }),
        helper.accessor((row) => row.summary?.program ?? null, {
          id: 'program',
          // `program`, not `experiment_id`: the list response leaves `experiment_id` null for every corpus run.
          header: 'Program',
          enableSorting: false,
          cell: ({ getValue }) => (
            <span className="text-muted-foreground">{getValue() ?? '—'}</span>
          ),
        }),
        helper.accessor((row) => row.summary?.site ?? null, {
          id: 'site',
          header: 'Site',
          enableSorting: false,
          cell: ({ getValue }) => (
            <span className="text-muted-foreground">{getValue() ?? '—'}</span>
          ),
        }),
        helper.accessor((row) => row.durationHours, {
          id: 'duration',
          header: 'Duration',
          sortUndefined: 'last',
          meta: { align: 'right' },
          // Sans, not mono: a mono space opens a gap between the number and its unit.
          cell: ({ getValue }) => (
            <span className="font-sans">{formatDuration(getValue() ?? undefined)}</span>
          ),
        }),
        helper.accessor((row) => row.rawPoints, {
          id: 'readings',
          header: 'Readings',
          meta: { align: 'right' },
          cell: ({ getValue }) => (getValue() > 0 ? formatCount(getValue()) : '—'),
        }),
        ...columns.map((column) => {
          const key = columnKey(column);
          const panel = panelByCode.get(column.metricCode);
          const option = metricOptions.find((entry) => entry.code === column.metricCode);
          const { name, unit, mixed, digits } = summaryColumnFormat(
            option ?? { name: column.metricCode, unit: null },
            panel?.name,
            data.map((row) => row.cells[key]),
            unitsByMetric.get(column.metricCode)
          );
          const header = columnHeaderText(name, unit, column, anchorEvent);
          return helper.accessor((row) => row.cells[key]?.value ?? null, {
            id: key,
            meta: {
              align: 'right' as const,
              onRemove: () => onColumnsChange(columns.filter((entry) => columnKey(entry) !== key)),
            },
            // A run with no number sorts last in both directions.
            sortUndefined: 'last',
            header,
            cell: ({ row }) => {
              const cell = row.original.cells[key];
              const result = cell.atTime;
              const symbol = formatUnitSymbol(cell.unit);
              const { decimals = 0, places = 0 } = digits.get(symbol) ?? {};
              return (
                <>
                  {cell.value !== null ? (
                    <>
                      <ColumnValue text={formatColumnValue(cell.value, decimals)} places={places} />
                      {mixed && symbol && ` ${symbol}`}
                    </>
                  ) : (
                    <span className="text-muted-foreground">{cell.note ?? '—'}</span>
                  )}
                  {result?.distance_hours != null && (
                    <span className="flex justify-end gap-2 text-xs text-muted-foreground">
                      {(result.tie_count ?? 0) < 2 && result.observation_hours != null && (
                        <span>Nearest {formatElapsedHours(result.observation_hours, 2)}</span>
                      )}
                      <span>Distance {formatElapsedHours(result.distance_hours, 2)}</span>
                    </span>
                  )}
                </>
              );
            },
          });
        }),
      ]),
    [
      data,
      columns,
      unitsByMetric,
      panelByCode,
      metricOptions,
      anchorEvent,
      onColumnsChange,
      slotColor,
    ]
  );

  const columnVisibility = useMemo(
    () => ({
      program: varies(data, (row) => row.summary?.program ?? null),
      site: varies(data, (row) => row.summary?.site ?? null),
      duration: varies(data, (row) => formatDuration(row.durationHours ?? undefined)),
      readings: varies(data, (row) => row.rawPoints),
    }),
    [data]
  );

  const table = useTable({
    features,
    columns: tableColumns,
    data,
    getRowId: (row) => row.run.id,
    sortDescFirst: true,
    enableMultiSort: false,
    // `start`, not `left`: v9 names pin regions logically.
    initialState: { columnPinning: { start: ['run'], end: [] } },
    state: { sorting, columnVisibility },
    onSortingChange: setSorting,
  });

  return (
    <section
      className="relative rounded-lg border bg-card"
      aria-labelledby={headingId}
      data-testid="cohort-summary-table"
    >
      <header className="flex h-10 items-center gap-2 border-b px-3">
        <h2 id={headingId} className="shrink-0 text-sm font-medium">
          Cohort summary
        </h2>
        <span className="flex-1" />
        <AddColumnPopover
          metrics={plottedMetrics}
          columns={columns}
          anchorEvent={anchorEvent}
          onAdd={(column) => onColumnsChange([...columns, column])}
        />
      </header>
      <div ref={scrollerRef} className="overflow-auto" onScroll={measureOverflow}>
        <table className="w-full border-separate border-spacing-0 text-sm">
          <thead>
            {table.getHeaderGroups().map((headerGroup) => (
              <tr key={headerGroup.id}>
                {headerGroup.headers.map((header) => {
                  const meta = header.column.columnDef.meta;
                  const pinned = header.column.getIsPinned() === 'start';
                  const sorted = header.column.getIsSorted();
                  return (
                    <th
                      key={header.id}
                      scope="col"
                      aria-sort={
                        sorted ? (sorted === 'asc' ? 'ascending' : 'descending') : undefined
                      }
                      className={`group/th h-[30px] border-b bg-card px-2.5 text-xs font-medium whitespace-nowrap text-muted-foreground ${
                        meta?.align === 'right' ? 'text-right' : 'text-left'
                      } ${pinned ? 'sticky left-0 z-20 shadow-hairline-right' : ''}`}
                    >
                      <span
                        className={`flex items-center gap-1 ${
                          meta?.align === 'right' ? 'justify-end' : ''
                        }`}
                      >
                        {header.column.getCanSort() ? (
                          <button
                            type="button"
                            className="inline-flex items-center gap-1 rounded-sm hover:text-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
                            // Called, not passed: `getToggleSortingHandler` returns the handler. Passed directly, React
                            // invoked it with the click event and TanStack threw reading `event.columnDef`.
                            onClick={header.column.getToggleSortingHandler()}
                          >
                            <table.FlexRender header={header} />
                            {sorted === 'asc' && (
                              <IconArrowUp aria-hidden="true" className="size-3" />
                            )}
                            {sorted === 'desc' && (
                              <IconArrowDown aria-hidden="true" className="size-3" />
                            )}
                            {!sorted && (
                              <IconArrowsSort
                                aria-hidden="true"
                                className="size-3 opacity-0 group-hover/th:opacity-100"
                              />
                            )}
                          </button>
                        ) : (
                          <table.FlexRender header={header} />
                        )}
                        {meta?.onRemove && (
                          <button
                            type="button"
                            onClick={meta.onRemove}
                            aria-label="Remove column"
                            // eslint-disable-next-line shadcn/no-arbitrary-values -- off the design pack's scale, kept as rendered (#160)
                            className="inline-flex size-4 items-center justify-center rounded-[3px] hover:bg-accent hover:text-accent-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
                          >
                            <IconX aria-hidden="true" className="size-3" />
                          </button>
                        )}
                      </span>
                    </th>
                  );
                })}
              </tr>
            ))}
          </thead>
          <tbody>
            {table.getRowModel().rows.map((row) => (
              <tr key={row.id} className="group">
                {row.getVisibleCells().map((cell) => {
                  const meta = cell.column.columnDef.meta;
                  const pinned = cell.column.getIsPinned() === 'start';
                  const numeric = meta?.align === 'right';
                  return (
                    <td
                      key={cell.id}
                      className={`h-[33px] border-b px-2.5 whitespace-nowrap group-hover:bg-accent ${
                        numeric ? 'text-right font-mono text-mono tabular-nums' : 'text-sm'
                      } ${
                        pinned
                          ? 'sticky left-0 z-10 bg-card shadow-hairline-right group-hover:bg-accent'
                          : ''
                      }`}
                    >
                      <table.FlexRender cell={cell} />
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {overflowsEnd && (
        <div
          aria-hidden="true"
          data-testid="cohort-summary-more"
          className="pointer-events-none absolute top-10 right-0 bottom-0 w-10 rounded-br-lg bg-linear-to-l from-card to-transparent"
        />
      )}
    </section>
  );
}
