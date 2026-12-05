'use client';

import { IconArrowsSort, IconSortAscending, IconSortDescending, IconX } from '@tabler/icons-react';
import { Link } from '@tanstack/react-router';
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
import { useCallback, useMemo, useRef, useState } from 'react';
import { StatusBadge } from '@/components/ui/badge';
import { Checkbox } from '@/components/ui/checkbox';
import { formatDate, timestampTitle } from '@/lib/format-timestamp';
import { cn } from '@/lib/utils';
import type { RunSortField } from '@/lib/validation/runs.schema';
import { useNarrowContainer } from '../hooks/use-narrow-container';
import { type GroupedRow, groupData, toggleGroupExpansion } from '../lib/grouping';
import { NARROW_CONTAINER_WIDTH } from '../lib/narrow-container';
import { DEFAULT_RUNS_SORT, type RunsSort } from '../lib/run-sort';
import { formatDuration } from '../lib/run-utils';
import type { GroupingOption, RunsDensity, RunView } from '../types';
import { GroupRow } from './group-row';

export type { RunsSort };

interface RunsColumnMeta {
  align?: 'right';
  unit?: string;
  aggregation?: string;
  pinned?: 'select' | 'name';
  width: number;
  fullLabel?: string;
  droppable?: boolean;
  onRemove?: () => void;
}

// No sorted, filtered, grouped or paginated row model: the server does all four.
export const runsTableFeatures = tableFeatures({
  rowSelectionFeature,
  rowSortingFeature,
  columnSizingFeature,
  columnMeta: {} as RunsColumnMeta,
});

const features = runsTableFeatures;

const helper = createColumnHelper<typeof features, GroupedRow>();

// Column ids are the server's sort field names; a header sorts by its own id.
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

const NUMERIC_CELL = 'text-right tabular-nums';

function buildOwnColumns(density: RunsDensity, onCompareRun: (run: RunView) => void) {
  const leading = helper.columns([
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
              to="/runs/$id"
              params={{ id: run.id }}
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
  ]);
  const timing = helper.columns([
    helper.accessor((row) => row.data?.startTime, {
      id: 'start_time',
      header: 'Started',
      size: 112,
      meta: { width: 112 },
      cell: ({ row }) => {
        const startTime = row.original.data?.startTime;
        return (
          <span className="font-mono text-mono tabular-nums" title={timestampTitle(startTime)}>
            {formatDate(startTime)}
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
        <span className="font-mono text-mono tabular-nums">
          {formatDuration(row.original.data?.durationHours)}
        </span>
      ),
    }),
  ]);
  const actions = helper.display({
    id: 'actions',
    size: 100,
    meta: { width: 100, align: 'right' },
    header: () => <span className="sr-only">Row actions</span>,
    cell: ({ row }) => {
      const run = row.original.data;
      if (!run) return null;
      return (
        // hover *and* focus-within, never hover-only: keyboard focus must reveal the actions too.
        <span className="flex justify-end gap-0.5 opacity-0 transition-opacity group-hover/row:opacity-100 group-focus-within/row:opacity-100">
          <Link
            to="/runs/$id"
            params={{ id: run.id }}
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
  });
  return { leading, timing, actions };
}

function assembleColumns(options: {
  own: ReturnType<typeof buildOwnColumns>;
  runColumns: readonly ReturnType<typeof helper.display>[];
  metricColumns: readonly ReturnType<typeof helper.display>[];
  narrow: boolean;
}) {
  const { own, runColumns, metricColumns, narrow } = options;
  const columns = [...own.leading, ...runColumns, ...own.timing, ...metricColumns, own.actions];
  // Dropped, not hidden: a hidden column still adds its min-width to the scroll width.
  return narrow ? columns.filter((column) => column.meta?.droppable !== true) : columns;
}

// Explicit lines: a single wrapping row took three lines and pushed the header row to
// 73px (#570).
function headerLines(
  label: React.ReactNode,
  meta: RunsColumnMeta | undefined,
  sortGlyph: React.ReactNode
) {
  const right = meta?.align === 'right';
  return (
    <>
      <span
        className={cn('flex w-full min-w-0 items-center gap-1 leading-4', right && 'justify-end')}
      >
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
  onCompareRun?: (run: RunView) => void;
  groupBy: GroupingOption;
  density?: RunsDensity;
  experimentNames?: ReadonlyMap<string, string>;
  sort?: RunsSort;
  onSortChange?: (sort: RunsSort) => void;
  runColumns?: readonly ReturnType<typeof helper.display>[];
  metricColumns?: readonly ReturnType<typeof helper.display>[];
  footer?: React.ReactNode;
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

  const compareRun = useCallback((run: RunView) => onCompareRun?.(run), [onCompareRun]);

  // Measured on the card, not the scrollport: the scrollport's width moves with its own
  // vertical scrollbar.
  const cardRef = useRef<HTMLDivElement>(null);
  const narrow = useNarrowContainer(cardRef, NARROW_CONTAINER_WIDTH);
  // Memoised apart from the summary columns, which change when the summaries load: a new
  // `cell` function remounts its column and takes keyboard focus off a run link.
  const own = useMemo(() => buildOwnColumns(density, compareRun), [compareRun, density]);
  const columns = useMemo(
    () => assembleColumns({ own, runColumns, metricColumns, narrow }),
    [metricColumns, narrow, own, runColumns]
  );

  // TanStack's `rowSelection` is the visible page only; the workspace-wide set lives in
  // `useRunsSelection` (#463).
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
      // Re-selecting the default order clears the sort so it stays out of the URL.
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
    // The rows are always sorted by something, so an "unsorted" header state would lie.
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

  const cellClass = (meta: RunsColumnMeta | undefined, selected: boolean) =>
    cn(
      'truncate border-b px-2.5 py-0 align-middle',
      selected
        ? 'bg-accent'
        : // eslint-disable-next-line shadcn/no-arbitrary-values -- off the design pack's scale, kept as rendered (#160)
          'bg-card group-hover/row:bg-[color-mix(in_srgb,var(--accent)_55%,var(--card))]',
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
      {/* overflow-auto here: the sticky header resolves against the nearest scroll container, so
          this box must be the one that scrolls. */}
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
                      title={meta?.fullLabel}
                      aria-sort={
                        column.getCanSort() ? (sorted ? ARIA_SORT[sorted] : 'none') : undefined
                      }
                      className={cn(
                        'bg-card group/th sticky top-0 z-2 h-[46px] px-2.5 pt-0 pb-2 align-bottom text-xs font-medium',
                        // A collapsed border is lost under a sticky cell, so the header draws its own rule.
                        'shadow-hairline-bottom',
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
                          {headerLines(<table.FlexRender header={header} />, meta, null)}
                        </span>
                      )}
                      {meta?.onRemove ? (
                        <button
                          type="button"
                          onClick={meta.onRemove}
                          aria-label={`Remove the ${meta.fullLabel ?? 'metric'} column`}
                          title="Remove column"
                          // eslint-disable-next-line shadcn/no-arbitrary-values -- off the design pack's scale, kept as rendered (#160)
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

// One `<tbody>` per group, so the group's toggle has a single element to name in
// `aria-controls`.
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
