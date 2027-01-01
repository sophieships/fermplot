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
  useImperativeHandle,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { LineSample } from '@/components/charts/line-sample';
import { ColumnValue } from '@/components/column-value';
import { StatusBadge } from '@/components/ui/badge';

import {
  columnHeaderText,
  columnKey,
  meetingSheet,
  rankRuns,
  summaryColumnFormat,
} from '@/features/comparison/lib/compare-summary';
import { dynamic } from '@/lib/dynamic';
import { formatColumnValue, formatElapsedHours } from '@/lib/format-measurement';
import { formatCount } from '@/lib/format-number';
import { formatDuration } from '@/lib/run-utils';
import { formatUnitSymbol } from '@/lib/units';
import {
  type CohortSummaryTableProps,
  type SummaryRow,
  useSummaryRows,
} from '../hooks/use-summary-rows';
import type { MeetingColumn } from '../lib/meeting-columns';
import { AddColumnPopover } from './add-column-popover';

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

const MeetingPicker = dynamic(() => import('./meeting-picker').then((m) => m.MeetingPicker), {
  loading: () => <></>,
});

export function CohortSummaryTable(props: CohortSummaryTableProps) {
  const {
    catalog,
    comparisonRuns,
    columns,
    metricOptions,
    plottedMetrics,
    panels,
    anchorEvent = null,
    slotColor,
    onColumnsChange,
  } = props;
  const [selected, setSelected] = useState<string[]>([]);
  const [calculations, setCalculations] = useState<MeetingColumn[]>([]);
  const [picker, setPicker] = useState<boolean>();
  const [sorting, setSorting] = useState<SortingState>([]);
  const headingId = useId();
  const scrollerRef = useRef<HTMLDivElement>(null);
  const [overflowsEnd, measureOverflow] = useOverflowsEnd(scrollerRef);

  const { data, unitsByMetric } = useSummaryRows(props, calculations);
  const ranking = useMemo(() => rankRuns(data, sorting[0]), [data, sorting]);
  const tableColumns = useMemo(
    () =>
      helper.columns([
        helper.accessor((row) => row.run.name, {
          id: 'run',
          header: 'Run',
          cell: ({ row }) => (
            <span className="flex items-center gap-2 whitespace-nowrap">
              <input
                type="checkbox"
                aria-label={`Select ${row.original.run.name}`}
                checked={selected.includes(row.id)}
                onChange={(e) =>
                  setSelected(
                    e.target.checked
                      ? [...selected, row.id]
                      : selected.filter((id) => id !== row.id)
                  )
                }
              />
              <LineSample
                color={
                  row.original.run.failed
                    ? 'var(--muted-foreground)'
                    : slotColor(row.original.run.slot)
                }
                dash={row.original.run.dash}
              />
              <span className="font-medium">{row.original.run.name}</span>
              {ranking.get(row.id) && <span className="text-xs">{ranking.get(row.id)}</span>}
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
          cell: ({ getValue }) => (
            <span className="text-muted-foreground">{getValue() ?? '—'}</span>
          ),
        }),
        helper.accessor((row) => row.summary?.site ?? null, {
          id: 'site',
          header: 'Site',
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
        ...[...columns, ...calculations].map((column) => {
          const calculated = 'key' in column;
          const key = calculated ? column.key : columnKey(column);
          const code = calculated ? key : column.metricCode;
          const matchingPanels = panels.filter((panel) => panel.metricCode === code);
          const option = metricOptions.find((entry) => entry.code === code);
          const { name, unit, mixed, digits } = summaryColumnFormat(
            option ?? { name: code, unit: null },
            matchingPanels.length === 1 ? matchingPanels[0].name : undefined,
            data.map((row) => row.cells[key]),
            unitsByMetric.get(code)
          );
          const header = calculated
            ? column.name
            : columnHeaderText(name, unit, column, anchorEvent);
          return helper.accessor((row) => row.cells[key]?.value ?? undefined, {
            id: key,
            meta: {
              align: 'right' as const,
              onRemove: () =>
                calculated
                  ? setCalculations(calculations.filter((c) => c.key !== key))
                  : onColumnsChange(columns.filter((entry) => columnKey(entry) !== key)),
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
                      {(mixed || calculated) && symbol && ` ${symbol}`}
                      {cell.source && cell.time && (
                        <span className="block font-sans text-xs text-muted-foreground">
                          {cell.mixedSource && <strong>Mixed sources · </strong>}
                          {cell.source} · {cell.time}
                          {cell.detail && (
                            <details className="max-w-72 whitespace-normal">
                              <summary>Scale assumptions</summary>
                              {cell.detail}
                            </details>
                          )}
                        </span>
                      )}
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
      ranking,
      selected,
      calculations,
      data,
      columns,
      unitsByMetric,
      panels,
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

  function sheet(onlySelected: boolean) {
    return meetingSheet(
      table
        .getRowModel()
        .rows.filter((r) => !onlySelected || selected.includes(r.id))
        .map((r) => r.original),
      table
        .getHeaderGroups()
        .flatMap((group) => group.headers.map((h) => h.column))
        .filter((c) => c.columnDef.meta?.onRemove)
        .map((c) => ({ key: c.id, header: String(c.columnDef.header) })),
      ranking
    );
  }
  useImperativeHandle(props.meetingRef, () => () => sheet(false));
  async function copyRows() {
    const { copyMeeting } = await import('../lib/meeting-copy');
    await copyMeeting(sheet(true));
  }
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
        {selected.length > 0 && (
          <button type="button" className="text-sm underline" onClick={() => void copyRows()}>
            Copy selected ({selected.length})
          </button>
        )}
        {catalog && comparisonRuns && (
          <button
            type="button"
            className="text-sm underline"
            aria-expanded={picker ?? false}
            onClick={() => setPicker(!picker)}
          >
            Calculated columns
          </button>
        )}
        <AddColumnPopover
          metrics={plottedMetrics}
          columns={columns}
          anchorEvent={anchorEvent}
          onAdd={(column) => onColumnsChange([...columns, column])}
        />
      </header>
      {picker !== undefined && catalog && comparisonRuns && (
        <div hidden={!picker}>
          <MeetingPicker
            catalog={catalog}
            runs={comparisonRuns}
            selected={calculations}
            onSelect={setCalculations}
          />
        </div>
      )}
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
