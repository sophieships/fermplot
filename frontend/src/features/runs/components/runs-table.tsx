'use client';

import {
  IconArrowsSort,
  IconSortAscending,
  IconSortDescending,
  IconX,
} from '@tabler/icons-react';
import {
  type ColumnSort,
  columnSizingFeature,
  createColumnHelper,
  type Row,
  type RowSelectionState,
  rowSelectionFeature,
  rowSortingFeature,
  type SortingState,
  tableFeatures,
  type Updater,
  useTable,
} from '@tanstack/react-table';
import Link from 'next/link';
import { useCallback, useMemo, useRef, useState } from 'react';
import { StatusBadge } from '@/components/ui/badge';
import { Checkbox } from '@/components/ui/checkbox';
import { cn } from '@/lib/utils';
import type { RunSortField } from '@/lib/validation/runs.schema';
import { useNarrowContainer } from '../hooks/use-narrow-container';
import { type GroupedRow, groupData, toggleGroupExpansion } from '../lib/grouping';
import { NARROW_CONTAINER_WIDTH } from '../lib/narrow-container';
import { DEFAULT_RUNS_SORT, type RunsSort } from '../lib/run-sort';
import { formatDuration, formatRunDate, runTimestampTitle } from '../lib/run-utils';
import type { GroupingOption, RunsDensity, RunView } from '../types';
import { GroupRow } from './group-row';

// Re-exported so callers that already import the table keep their one import; the type
// itself lives beside the default order it describes.
export type { RunsSort };

interface RunsColumnMeta {
  align?: 'right';
  /** The mono unit line under a metric column's name. */
  unit?: string;
  /** The aggregation line under it — `last`, `max`. */
  aggregation?: string;
  /** Pinned columns keep their own background so they cover the cells scrolling under. */
  pinned?: 'select' | 'name';
  /** Fixed width in px, straight from the spec's column table. */
  width: number;
  /** The untruncated header, for `title`, where the label can outrun its column. */
  fullLabel?: string;
  /** Dropped first when the container narrows. */
  droppable?: boolean;
  /** Present on the columns a reader added, and the one click that takes them away. */
  onRemove?: () => void;
}

// Only what this table uses. No sorted, filtered, grouped or paginated row model is
// registered: the server does all four, so the core row model renders the page it sent,
// in the order it sent it.
export const runsTableFeatures = tableFeatures({
  rowSelectionFeature,
  rowSortingFeature,
  columnSizingFeature,
  columnMeta: {} as RunsColumnMeta,
});

// The alias keeps every `typeof features` below readable while the exported name
// is the one other modules build columns against.
const features = runsTableFeatures;

const helper = createColumnHelper<typeof features, GroupedRow>();

/**
 * Column ids are the server's sort field names, so a header knows what to ask for without
 * a second table mapping the two vocabularies onto each other.
 */
const SORT_FIELDS: ReadonlySet<string> = new Set<RunSortField>([
  'name',
  'status',
  'start_time',
  'end_time',
  'duration_hours',
  'created_at',
  'program',
  'site',
  'scale_l',
]);

/** The id the DOM gives a group's rows, so its toggle can name them in `aria-controls`. */
function groupRegionId(groupKey: string): string {
  return `runs-group-${groupKey}`;
}

export function mergeVisibleSelection(
  selectedIds: Set<string>,
  representedIds: Set<string>,
  previousSelection: Set<string>
): Set<string> {
  const merged = new Set(selectedIds);
  for (const runId of previousSelection) {
    if (!representedIds.has(runId)) merged.add(runId);
  }
  return merged;
}

/** Right-aligned figures, so two rows' digits line up under each other. */
const NUMERIC_CELL = 'text-right font-variant-numeric tabular-nums';

/**
 * The ten columns, in the spec's order and at the spec's widths.
 *
 * Built per render rather than declared once because the row actions need the caller's
 * navigation and the metric columns are chosen by the reader.
 */
function buildColumns(options: {
  density: RunsDensity;
  onCompareRun: (run: RunView) => void;
  runColumns: readonly ReturnType<typeof helper.display>[];
  metricColumns: readonly ReturnType<typeof helper.display>[];
  /** In a narrow container the droppable columns are not built at all. */
  narrow: boolean;
}) {
  const { density, onCompareRun, runColumns, metricColumns, narrow } = options;
  const columns = helper.columns([
    helper.display({
      id: 'select',
      size: 36,
      meta: { width: 36, pinned: 'select' },
      header: () => null,
      cell: () => null,
    }),
    helper.accessor((row) => row.data?.name, {
      id: 'name',
      header: 'Run',
      size: 204,
      meta: { width: 204, pinned: 'name' },
      cell: ({ row }) => {
        const run = row.original.data;
        if (!run) return null;
        const second = [run.program, run.site].filter(Boolean).join(' · ');
        return (
          <>
            <Link
              href={`/runs/${run.id}`}
              // No prefetch. There is no loading.tsx above /runs/[id], so Next prefetches
              // the whole RSC payload for every row that scrolls into view — one page fired
              // ten of them at once and the origin shed three with a 503.
              prefetch={false}
              className="block truncate leading-tight font-medium outline-none hover:underline focus-visible:underline"
              onClick={(event) => event.stopPropagation()}
            >
              {run.name}
            </Link>
            {density === 'comfortable' && second ? (
              <span className="text-muted-foreground mt-px block truncate text-xs leading-tight">
                {second}
              </span>
            ) : null}
          </>
        );
      },
    }),
    helper.accessor((row) => row.data?.status, {
      id: 'status',
      header: 'Status',
      size: 92,
      meta: { width: 92 },
      cell: ({ row }) => {
        const status = row.original.data?.status;
        return status ? <StatusBadge status={status} className="h-5 px-2 py-0" /> : null;
      },
    }),
    // Quality and the trend belong among the run's own facts, before the dates.
    ...runColumns,
    helper.accessor((row) => row.data?.startTime, {
      id: 'start_time',
      header: 'Started',
      size: 112,
      meta: { width: 112 },
      cell: ({ row }) => {
        const startTime = row.original.data?.startTime;
        return (
          <span className="font-mono text-[13px] tabular-nums" title={runTimestampTitle(startTime)}>
            {formatRunDate(startTime)}
          </span>
        );
      },
    }),
    helper.accessor((row) => row.data?.durationHours, {
      id: 'duration_hours',
      header: 'Duration',
      size: 88,
      meta: { width: 88 },
      cell: ({ row }) => (
        <span className="font-mono text-[13px] tabular-nums">
          {formatDuration(row.original.data?.durationHours)}
        </span>
      ),
    }),
    // The reader's own columns come after Duration, where the spec's table puts them.
    ...metricColumns,
    helper.display({
      id: 'actions',
      size: 100,
      meta: { width: 100, align: 'right' },
      header: () => <span className="sr-only">Row actions</span>,
      cell: ({ row }) => {
        const run = row.original.data;
        if (!run) return null;
        return (
          // Revealed by hover *and* focus-within, never hover-only: a keyboard reader
          // tabbing into the row has to be shown the same two actions a pointer gets.
          <span className="flex justify-end gap-0.5 opacity-0 transition-opacity group-hover/row:opacity-100 group-focus-within/row:opacity-100">
            <Link
              href={`/runs/${run.id}`}
              prefetch={false}
              onClick={(event) => event.stopPropagation()}
              className="text-primary hover:bg-accent focus-visible:ring-ring flex h-[22px] items-center rounded px-1.5 text-xs font-medium outline-none focus-visible:ring-2"
            >
              Open
            </Link>
            <button
              type="button"
              onClick={(event) => {
                event.stopPropagation();
                onCompareRun(run);
              }}
              className="text-primary hover:bg-accent focus-visible:ring-ring flex h-[22px] items-center rounded px-1.5 text-xs font-medium outline-none focus-visible:ring-2"
            >
              Compare
            </button>
          </span>
        );
      },
    }),
  ]);
  // Dropped rather than hidden: a column the table still counts is 80px of min-width the
  // container has to scroll, which is the whole point of dropping it. The trend is the one
  // column marked droppable — the sparkline is the only cell on the row whose meaning
  // survives being read out of the run's other columns.
  //
  // Eight columns are 884 and seven are 804, four short of the 808 the spec names for 375.
  // The spec's own widths do not add to 808 either; 804 is what its column table says.
  return narrow ? columns.filter((column) => column.meta?.droppable !== true) : columns;
}

/**
 * The one or two lines a column header is made of.
 *
 * A metric column says three things — name, unit and aggregation — and the spec gives it
 * two lines inside 46px to say them in. Laid out as a single wrapping row they took three
 * lines and pushed the header row to 73 (#570), so the lines are explicit here: name and
 * mono unit on the first, `· aggregation` and the sort glyph on the second. Every other
 * column has nothing to put on a second line and keeps its glyph on the first.
 */
function headerLines(
  label: React.ReactNode,
  meta: RunsColumnMeta | undefined,
  sortGlyph: React.ReactNode
) {
  const right = meta?.align === 'right';
  return (
    <>
      <span className={cn('flex w-full min-w-0 items-center gap-1 leading-4', right && 'justify-end')}>
        {/* Truncated rather than wrapped: a metric called "Product Concentration" is wider
            than any column the spec allows. The untruncated label is the cell's `title`. */}
        <span className="min-w-0 truncate">{label}</span>
        {meta?.unit ? (
          <span className="text-muted-foreground shrink-0 font-mono text-xs font-normal">
            {meta.unit}
          </span>
        ) : null}
        {meta?.aggregation ? null : sortGlyph}
      </span>
      {meta?.aggregation ? (
        <span className="flex w-full min-w-0 items-center justify-end gap-1 leading-4">
          <span className="text-muted-foreground/80 truncate text-xs font-normal">
            {`· ${meta.aggregation}`}
          </span>
          {sortGlyph}
        </span>
      ) : null}
    </>
  );
}

const DENSITY_ROW_CLASS = {
  compact: 'h-7',
  comfortable: 'h-[38px]',
} as const;

const ARIA_SORT = { asc: 'ascending', desc: 'descending' } as const;



interface RunsTableProps {
  runs: RunView[];
  loading?: boolean;
  onRowClick?: (run: RunView) => void;
  selectedRunIds?: Set<string>;
  onSelectionChange: (selectedIds: Set<string>) => void;
  /** Compare this one run, from its row. */
  onCompareRun?: (run: RunView) => void;
  groupBy: GroupingOption;
  density?: RunsDensity;
  /** Experiment names by id, for the group headers when grouping by experiment. */
  experimentNames?: ReadonlyMap<string, string>;
  /** The order the server applied, or `null` for the list's default. */
  sort?: RunsSort;
  /** Absent, the headers are plain text: there is nowhere for a sort to be recorded. */
  onSortChange?: (sort: RunsSort) => void;
  /** Quality and the trend, which sit among the run's own facts. */
  runColumns?: readonly ReturnType<typeof helper.display>[];
  /** The metric columns the reader added, which follow Duration. */
  metricColumns?: readonly ReturnType<typeof helper.display>[];
  /** Rendered in the table card's footer, under the scrollport. */
  footer?: React.ReactNode;
  /** Rendered in place of the rows — the "no matches" message. */
  emptyBody?: React.ReactNode;
}

export function RunsTable({
  runs,
  loading = false,
  onRowClick,
  selectedRunIds = new Set(),
  onSelectionChange,
  onCompareRun,
  groupBy,
  density = 'comfortable',
  experimentNames,
  sort = null,
  onSortChange,
  runColumns = [],
  metricColumns = [],
  footer,
  emptyBody,
}: RunsTableProps) {
  // Groups open by default: a grouped list whose groups are all shut shows the reader a
  // list of headings where they asked for their runs.
  const [closedGroups, setClosedGroups] = useState<Set<string>>(() => new Set());
  const openGroups = useMemo(() => {
    const keys = new Set<string>();
    for (const row of groupData(runs, groupBy, new Set(), experimentNames)) {
      if (row.rowType === 'group' && row.groupKey && !closedGroups.has(row.groupKey)) {
        keys.add(row.groupKey);
      }
    }
    return keys;
  }, [closedGroups, experimentNames, groupBy, runs]);

  const toggleGroup = useCallback(
    (groupKey: string) => setClosedGroups((previous) => toggleGroupExpansion(previous, groupKey)),
    []
  );

  const displayData = useMemo(
    () => groupData(runs, groupBy, openGroups, experimentNames),
    [runs, groupBy, openGroups, experimentNames]
  );

  const pageRunIds = useMemo(
    () =>
      displayData
        .filter((row) => row.rowType === 'data' && row.data)
        .map((row) => row.data?.id as string),
    [displayData]
  );

  const compareRun = useCallback(
    (run: RunView) => onCompareRun?.(run),
    [onCompareRun]
  );

  // Asked of the card, not the viewport: beside the expanded sidebar an 800px viewport
  // leaves it 500 wide, narrower than a 767px viewport leaves it once the sidebar has
  // gone. The card rather than the scrollport inside it, because the scrollport's width
  // moves with its own vertical scrollbar, and the columns decide how tall the table is.
  const cardRef = useRef<HTMLDivElement>(null);
  const narrow = useNarrowContainer(cardRef, NARROW_CONTAINER_WIDTH);
  const columns = useMemo(
    () => buildColumns({ density, onCompareRun: compareRun, runColumns, metricColumns, narrow }),
    [compareRun, density, metricColumns, narrow, runColumns]
  );

  // TanStack's `rowSelection` is the visible page only; the workspace-wide set lives in
  // `useRunsSelection`, which is why a selection survives paging (#463).
  const rowSelection = useMemo(() => {
    const selection: RowSelectionState = {};
    for (const runId of pageRunIds) {
      if (selectedRunIds.has(runId)) selection[`run-${runId}`] = true;
    }
    return selection;
  }, [pageRunIds, selectedRunIds]);

  const sorting = useMemo<SortingState>(() => {
    const applied = sort ?? DEFAULT_RUNS_SORT;
    return [{ id: applied.field, desc: applied.order === 'desc' }];
  }, [sort]);

  const onSortingChange = useCallback(
    (updater: Updater<SortingState>) => {
      if (!onSortChange) return;
      const next = typeof updater === 'function' ? updater(sorting) : updater;
      const [first]: (ColumnSort | undefined)[] = next;
      if (!first || !SORT_FIELDS.has(first.id)) {
        onSortChange(null);
        return;
      }
      // Asking for the default order again is asking for no order at all, so the URL stays
      // clean and a shared link says only what was chosen.
      if (
        first.id === DEFAULT_RUNS_SORT.field &&
        (first.desc ? 'desc' : 'asc') === DEFAULT_RUNS_SORT.order
      ) {
        onSortChange(null);
        return;
      }
      onSortChange({ field: first.id as RunSortField, order: first.desc ? 'desc' : 'asc' });
    },
    [onSortChange, sorting]
  );

  const onRowSelectionChange = useCallback(
    (updater: Updater<RowSelectionState>) => {
      const next = typeof updater === 'function' ? updater(rowSelection) : updater;
      const visible = new Set(pageRunIds.filter((runId) => next[`run-${runId}`] === true));
      onSelectionChange(mergeVisibleSelection(visible, new Set(pageRunIds), selectedRunIds));
    },
    [onSelectionChange, pageRunIds, rowSelection, selectedRunIds]
  );

  const table = useTable({
    features,
    columns,
    data: displayData,
    getRowId: (row) =>
      row.rowType === 'data' && row.data ? `run-${row.data.id}` : `group-${row.groupKey}`,
    manualSorting: true,
    enableSorting: Boolean(onSortChange),
    sortDescFirst: false,
    // No third "unsorted" step: the list always has an order and the header always says
    // which, so a cycle through nothing would show a header pointing at no column while
    // the rows were still sorted by Started.
    enableSortingRemoval: false,
    enableMultiSort: false,
    enableRowSelection: (row: Row<typeof features, GroupedRow>) => row.original.rowType === 'data',
    enableSubRowSelection: false,
    state: { sorting, rowSelection },
    onSortingChange,
    onRowSelectionChange,
  });

  const rows = table.getRowModel().rows;
  const leafColumns = table.getAllLeafColumns();
  const columnCount = leafColumns.length;
  const minWidth = leafColumns.reduce(
    (total, column) => total + (column.columnDef.meta?.width ?? column.getSize()),
    0
  );
  const rowClass = DENSITY_ROW_CLASS[density];
  const allSelected = pageRunIds.length > 0 && pageRunIds.every((id) => selectedRunIds.has(id));
  const someSelected = !allSelected && pageRunIds.some((id) => selectedRunIds.has(id));

  /** Pinned cells sit over the cells scrolling beneath, so they carry their own surface. */
  const cellClass = (meta: RunsColumnMeta | undefined, selected: boolean) =>
    cn(
      'h-inherit truncate border-b px-2.5 py-0 align-middle',
      selected ? 'bg-accent' : 'bg-card group-hover/row:bg-[color-mix(in_srgb,var(--accent)_55%,var(--card))]',
      meta?.align === 'right' && NUMERIC_CELL,
      meta?.pinned === 'select' && 'sticky left-0 z-1',
      meta?.pinned === 'name' && 'sticky left-9 z-1'
    );

  const renderDataRow = (row: Row<typeof features, GroupedRow>) => {
    const run = row.original.data;
    if (!run) return null;
    const selected = row.getIsSelected();
    return (
      <tr
        key={row.id}
        id={`runs-row-${run.id}`}
        data-state={selected ? 'selected' : undefined}
        className={cn('group/row', rowClass)}
        onClick={() => onRowClick?.(run)}
      >
        <td className={cellClass({ width: 36, pinned: 'select' }, selected)}>
          <Checkbox
            aria-label={`Select ${run.name}`}
            checked={selected}
            onCheckedChange={(checked) => row.toggleSelected(checked === true)}
            onClick={(event) => event.stopPropagation()}
          />
        </td>
        {row
          .getAllCells()
          .slice(1)
          .map((cell) => (
            <td key={cell.id} className={cellClass(cell.column.columnDef.meta, selected)}>
              <table.FlexRender cell={cell} />
            </td>
          ))}
      </tr>
    );
  };

  return (
    <div
      ref={cardRef}
      className="bg-card flex h-full min-h-0 flex-col overflow-hidden rounded-lg border"
    >
      {/* The scrollport: the table overflows here rather than on the page, and the sticky
          header resolves against this box, so it has to be the thing that scrolls. */}
      <div data-slot="table-container" className="h-full min-h-0 flex-1 overflow-auto">
        <table
          aria-label="Run library"
          aria-busy={loading}
          className="w-full table-fixed border-separate border-spacing-0 text-sm"
          style={{ minWidth }}
        >
          <colgroup>
            {leafColumns.map((column) => (
              <col key={column.id} style={{ width: column.columnDef.meta?.width }} />
            ))}
          </colgroup>
          <thead>
            {table.getHeaderGroups().map((headerGroup) => (
              <tr key={headerGroup.id} className="h-[46px]">
                {headerGroup.headers.map((header) => {
                  const column = header.column;
                  const meta = column.columnDef.meta;
                  const sorted = column.getCanSort() ? column.getIsSorted() : false;
                  const SortIcon =
                    sorted === 'asc'
                      ? IconSortAscending
                      : sorted === 'desc'
                        ? IconSortDescending
                        : IconArrowsSort;
                  return (
                    <th
                      key={header.id}
                      scope="col"
                      // On the cell, so the untruncated label is offered wherever the
                      // reader rests in it, not only over the clipped span. A `title`
                      // here is also the header's accessible description, which repeats
                      // the name whenever nothing is truncated; accepted over a tooltip
                      // that would come and go with the column's width.
                      title={meta?.fullLabel}
                      aria-sort={
                        column.getCanSort() ? (sorted ? ARIA_SORT[sorted] : 'none') : undefined
                      }
                      className={cn(
                        'bg-card group/th sticky top-0 z-2 h-[46px] px-2.5 pt-0 pb-2 align-bottom text-xs font-medium',
                        // A collapsed border would be lost under a sticky cell, so the
                        // header draws its own rule inside itself.
                        'shadow-[inset_0_-1px_0_var(--border)]',
                        sorted ? 'text-foreground' : 'text-muted-foreground',
                        meta?.align === 'right' ? 'text-right' : 'text-left',
                        meta?.pinned === 'select' && 'sticky left-0 z-3',
                        meta?.pinned === 'name' && 'sticky left-9 z-3'
                      )}
                    >
                      {header.id === 'select' ? (
                        <Checkbox
                          aria-label={
                            allSelected
                              ? 'Deselect all runs on this page'
                              : 'Select all runs on this page'
                          }
                          checked={allSelected ? true : someSelected ? 'indeterminate' : false}
                          disabled={pageRunIds.length === 0}
                          onCheckedChange={(checked) =>
                            table.toggleAllRowsSelected(checked === true)
                          }
                        />
                      ) : column.getCanSort() ? (
                        <button
                          type="button"
                          onClick={column.getToggleSortingHandler()}
                          className={cn(
                            'flex w-full min-w-0 flex-col rounded-sm outline-none',
                            'hover:text-foreground focus-visible:ring-ring/50 focus-visible:ring-[3px]'
                          )}
                        >
                          {headerLines(
                            <table.FlexRender header={header} />,
                            meta,
                            <SortIcon
                              aria-hidden="true"
                              className={cn(
                                'size-3.5 shrink-0',
                                sorted ? 'text-foreground' : 'text-muted-foreground/50'
                              )}
                            />
                          )}
                        </button>
                      ) : (
                        <span className="flex w-full min-w-0 flex-col">
                          {/* No glyph: a display column has no server sort field, and an
                              arrow on a header that cannot be clicked is an offer the
                              table does not keep. The slot it would occupy is still in
                              the column's width, as breathing room. */}
                          {headerLines(<table.FlexRender header={header} />, meta, null)}
                        </span>
                      )}
                      {meta?.onRemove ? (
                        // Over the cell's right edge rather than beside the label: the
                        // spec's 96px column has no room to spare, and this is the same
                        // reveal the row actions use — hover *and* focus-within, so a
                        // keyboard reader is shown it too.
                        <button
                          type="button"
                          onClick={meta.onRemove}
                          aria-label={`Remove the ${meta.fullLabel ?? 'metric'} column`}
                          // Its own tooltip, or the cell's would name the column over
                          // the one control that takes it away.
                          title="Remove column"
                          className="bg-card hover:bg-accent hover:text-accent-foreground focus-visible:ring-ring absolute top-1.5 right-1 flex size-4 items-center justify-center rounded-[3px] opacity-0 outline-none group-hover/th:opacity-100 group-focus-within/th:opacity-100 focus-visible:opacity-100 focus-visible:ring-2"
                        >
                          <IconX aria-hidden="true" className="size-3" />
                        </button>
                      ) : null}
                    </th>
                  );
                })}
              </tr>
            ))}
          </thead>
          {rows.length === 0 && emptyBody ? (
            <tbody>
              <tr>
                <td colSpan={columnCount} className="p-0">
                  {emptyBody}
                </td>
              </tr>
            </tbody>
          ) : groupBy === 'none' ? (
            <tbody>{rows.map(renderDataRow)}</tbody>
          ) : (
            groupSections(rows).map((section) => (
              <tbody key={section.groupKey} id={groupRegionId(section.groupKey)}>
                <GroupRow
                  groupKey={section.groupKey}
                  groupName={section.groupName}
                  groupCount={section.groupCount}
                  isExpanded={openGroups.has(section.groupKey)}
                  controls={groupRegionId(section.groupKey)}
                  columnCount={columnCount}
                  onToggle={toggleGroup}
                />
                {section.rows.map(renderDataRow)}
              </tbody>
            ))
          )}
        </table>
      </div>
      {footer ? (
        <div className="bg-card flex h-11 shrink-0 items-center gap-2.5 border-t px-3">
          {footer}
        </div>
      ) : null}
    </div>
  );
}

interface GroupSection {
  groupKey: string;
  groupName: string;
  groupCount: number;
  rows: Row<typeof features, GroupedRow>[];
}

/**
 * Re-fold the flat `GroupedRow[]` into the sections it came from.
 *
 * `grouping.ts` emits a group row followed by its (expanded) data rows. A real `<table>`
 * wants one `<tbody>` per group so the group's toggle has a single element to name in
 * `aria-controls`, expanded or collapsed.
 */
function groupSections(rows: Row<typeof features, GroupedRow>[]): GroupSection[] {
  const sections: GroupSection[] = [];
  for (const row of rows) {
    const source = row.original;
    if (source.rowType === 'group') {
      sections.push({
        groupKey: source.groupKey ?? row.id,
        groupName: source.groupName ?? '',
        groupCount: source.groupCount ?? 0,
        rows: [],
      });
      continue;
    }
    sections.at(-1)?.rows.push(row);
  }
  return sections;
}
