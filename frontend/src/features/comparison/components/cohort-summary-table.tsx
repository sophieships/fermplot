'use client';

import { IconArrowDown, IconArrowsSort, IconArrowUp, IconX } from '@tabler/icons-react';
import {
  columnPinningFeature,
  createColumnHelper,
  createSortedRowModel,
  rowSortingFeature,
  type SortingState,
  sortFn_alphanumeric,
  tableFeatures,
  useTable,
} from '@tanstack/react-table';
import { useMemo, useState } from 'react';
import { StatusBadge } from '@/components/ui/badge';
import type { CohortPanel } from '@/features/comparison/lib/compare-cohort';
import {
  aggregateSamples,
  type CompareColumn,
  columnHeaderParts,
  columnKey,
} from '@/features/comparison/lib/compare-summary';
import { formatDuration } from '@/features/runs/lib/run-utils';
import { formatMeasurementValue } from '@/lib/format-measurement';
import { formatUnitSymbol } from '@/lib/units';
import type { RunSummary } from '@/lib/validation/runs.schema';
import { AddColumnPopover } from './add-column-popover';
import type { CohortRun } from './cohort-strip';

/** What a column needs beyond its cell: how to align it, and how to unpick it. */
interface SummaryColumnMeta {
  align?: 'right';
  /** Present on an aggregation column, which is the only kind a reader added. */
  onRemove?: () => void;
}

// Sorting and pinning only. There is no server page here — the cohort is at most twelve
// rows, already in hand — so the sorted row model runs locally, and the run column is
// pinned left because it is the row's identity and the numbers are read against it.
const features = tableFeatures({
  rowSortingFeature,
  columnPinningFeature,
  columnMeta: {} as SummaryColumnMeta,
  sortFns: { alphanumeric: sortFn_alphanumeric },
  // The row model belongs on the feature set, not on `useTable`: the cohort is at most
  // twelve rows, already in hand, so the sort runs here rather than as another request.
  sortedRowModel: createSortedRowModel(),
});

/** One cell: a number to sort by, and the words that stand in when there is none. */
interface SummaryCell {
  value: number | null;
  /** Why there is no number — the run's own stored unit, or that it did not load. */
  note: string | null;
}

interface SummaryRow {
  run: CohortRun;
  summary: RunSummary | undefined;
  durationHours: number | null;
  rawPoints: number;
  cells: Record<string, SummaryCell>;
}

const helper = createColumnHelper<typeof features, SummaryRow>();

interface CohortSummaryTableProps {
  cohort: readonly CohortRun[];
  /** Run metadata for the fixed columns, keyed by id. */
  runsById: ReadonlyMap<string, RunSummary>;
  /** The plotted panels, which is where every aggregation reads its numbers from. */
  panels: readonly CohortPanel[];
  /** Every metric the cohort carries, so a column can be added for one not plotted. */
  metricOptions: readonly { code: string; name: string; unit: string | null }[];
  columns: readonly CompareColumn[];
  onColumnsChange: (columns: readonly CompareColumn[]) => void;
  slotColor: (slot: number) => string;
  /** Runs whose series did not load: their cells read "not loaded", never a dash. */
  failedRunIds: ReadonlySet<string>;
}

/**
 * The cohort, as numbers (#569).
 *
 * One row per run, the run column pinned, and one column per *aggregation* — because
 * "titer" is not a question and "titer at the end of the run" is. Headers read
 * `Titer g/L · last`: metric, then the unit in mono, then how the column reduced the
 * series. The July reference's `Titer [g/L] (Last)` spelt the same three things as
 * punctuation, and a reader had to parse brackets to find out which was which.
 *
 * The container scrolls; the page never does. A summary that pushes the charts off screen
 * to show its eighth column has stopped being a summary of them.
 */
export function CohortSummaryTable({
  cohort,
  runsById,
  panels,
  metricOptions,
  columns,
  onColumnsChange,
  slotColor,
  failedRunIds,
}: CohortSummaryTableProps) {
  const [sorting, setSorting] = useState<SortingState>([]);

  const panelByCode = useMemo(() => new Map(panels.map((panel) => [panel.code, panel])), [panels]);

  const data: SummaryRow[] = useMemo(
    () =>
      cohort.map((run) => {
        const cells: Record<string, SummaryCell> = {};
        for (const column of columns) {
          const panel = panelByCode.get(column.metricCode);
          const series = panel?.series.find((entry) => entry.runId === run.id);
          if (failedRunIds.has(run.id)) {
            cells[columnKey(column)] = { value: null, note: 'not loaded' };
          } else if (!series) {
            // Strict units keep a run off a panel; the cell says what that run *does*
            // report rather than printing a dash, which would read as "no data".
            const excluded = panel?.excluded.find((entry) => entry.runId === run.id);
            cells[columnKey(column)] = {
              value: null,
              note: excluded ? (formatUnitSymbol(excluded.unit) ?? 'no unit') : 'no series',
            };
          } else {
            cells[columnKey(column)] = {
              value: aggregateSamples(series.samples, column),
              note: null,
            };
          }
        }
        const summary = runsById.get(run.id);
        return {
          run,
          summary,
          durationHours: summary?.duration_hours ?? null,
          rawPoints: panels.reduce((total, panel) => {
            const series = panel.series.find((entry) => entry.runId === run.id);
            // `original_point_count` — what the run holds, not what the response carried
            // after decimation (#563).
            return total + (series?.originalPointCount ?? 0);
          }, 0),
          cells,
        };
      }),
    [cohort, runsById, columns, panelByCode, panels, failedRunIds]
  );

  const tableColumns = useMemo(
    () =>
      helper.columns([
        helper.accessor((row) => row.run.name, {
          id: 'run',
          header: 'Run',
          cell: ({ row }) => (
            <span className="flex items-center gap-2 whitespace-nowrap">
              <span
                aria-hidden="true"
                className="h-[3px] w-3 shrink-0 rounded-[2px]"
                style={{
                  backgroundColor: row.original.run.failed
                    ? 'var(--muted-foreground)'
                    : slotColor(row.original.run.slot),
                }}
              />
              <span className="font-medium">{row.original.run.name}</span>
              {row.original.summary && row.original.summary.status !== 'completed' && (
                <StatusBadge status={row.original.summary.status} className="text-xs" />
              )}
            </span>
          ),
        }),
        helper.accessor((row) => row.summary?.program ?? null, {
          id: 'program',
          // `program`, and named for it: the corpus's experiment link is `experiment_id`,
          // which the list response leaves null for every corpus run. A column headed
          // Experiment over a column of programs is a wrong label, not a loose one.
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
          cell: ({ getValue }) => formatDuration(getValue() ?? undefined),
        }),
        helper.accessor((row) => row.rawPoints, {
          id: 'raw',
          header: 'Raw points',
          meta: { align: 'right' },
          cell: ({ getValue }) => (getValue() > 0 ? getValue().toLocaleString() : '—'),
        }),
        ...columns.map((column) => {
          const key = columnKey(column);
          const panel = panelByCode.get(column.metricCode);
          const option = metricOptions.find((entry) => entry.code === column.metricCode);
          const parts = columnHeaderParts(
            panel?.name ?? option?.name ?? column.metricCode,
            panel?.unit ?? option?.unit ?? null,
            column
          );
          return helper.accessor((row) => row.cells[key]?.value ?? null, {
            id: key,
            meta: {
              align: 'right' as const,
              onRemove: () => onColumnsChange(columns.filter((entry) => columnKey(entry) !== key)),
            },
            // A run with no number for this column sorts last either way: it is not a
            // small value, it is an absent one, and a descending sort would bury it.
            sortUndefined: 'last',
            header: () => (
              <>
                {parts.name}
                {parts.unit && <span className="ml-1 font-mono font-normal">{parts.unit}</span>}
                <span className="ml-1 font-normal text-muted-foreground">{parts.aggregation}</span>
              </>
            ),
            cell: ({ row }) => {
              const cell = row.original.cells[key];
              return cell && cell.value !== null ? (
                formatMeasurementValue(cell.value)
              ) : (
                <span className="text-muted-foreground">{cell?.note ?? '—'}</span>
              );
            },
          });
        }),
      ]),
    [columns, panelByCode, metricOptions, onColumnsChange, slotColor]
  );

  const table = useTable({
    features,
    columns: tableColumns,
    data,
    getRowId: (row) => row.run.id,
    // First click descending: the question a numeric column answers is "which run is
    // highest", and asking for the lowest is one more click rather than the default.
    sortDescFirst: true,
    enableMultiSort: false,
    // `start`, not `left`: v9 names the regions logically, so an RTL layout pins the
    // run column where that reader's rows begin.
    initialState: { columnPinning: { start: ['run'], end: [] } },
    state: { sorting },
    onSortingChange: setSorting,
  });

  return (
    <section
      className="rounded-lg border bg-card"
      aria-label="Cohort summary"
      data-testid="cohort-summary-table"
    >
      <header className="flex h-10 items-center gap-2 border-b px-3">
        <h2 className="shrink-0 text-sm font-medium">Cohort summary</h2>
        {/* Hidden at 375, where a 40px header cannot hold it: the sentence wrapped to
            three lines and pushed the table down the screen to explain what "last" means
            in a column header that is already on screen. */}
        <span className="truncate text-xs text-muted-foreground max-sm:hidden">
          · <span className="font-mono tabular-nums">{cohort.length}</span>{' '}
          {cohort.length === 1 ? 'run' : 'runs'} · aggregations computed over each run’s own window
        </span>
        <span className="flex-1" />
        <AddColumnPopover
          metrics={metricOptions}
          columns={columns}
          onAdd={(column) => onColumnsChange([...columns, column])}
        />
      </header>
      {/* The container scrolls; the page never does. */}
      <div className="overflow-auto">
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
                      } ${pinned ? 'sticky left-0 z-20 shadow-[1px_0_0_var(--border)]' : ''}`}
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
                            // Called, not passed: `getToggleSortingHandler` *returns* the
                            // handler. Handed to React directly it was invoked with the
                            // click event, and TanStack read `event.columnDef` off it —
                            // a TypeError on every header click, and no sort ever ran.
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
                {row.getAllCells().map((cell) => {
                  const meta = cell.column.columnDef.meta;
                  const pinned = cell.column.getIsPinned() === 'start';
                  const numeric = meta?.align === 'right';
                  return (
                    <td
                      key={cell.id}
                      className={`h-[33px] border-b px-2.5 whitespace-nowrap group-hover:bg-accent ${
                        numeric ? 'text-right font-mono text-[13px] tabular-nums' : 'text-sm'
                      } ${
                        pinned
                          ? 'sticky left-0 z-10 bg-card shadow-[1px_0_0_var(--border)] group-hover:bg-accent'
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
    </section>
  );
}
