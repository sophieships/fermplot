'use client';

import {
  IconArrowsSort,
  IconDatabase,
  IconSortAscending,
  IconSortDescending,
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
import { useCallback, useMemo, useState } from 'react';
import { EmptyState } from '@/components/empty-state';
import { StatusBadge } from '@/components/ui/badge';
import { Checkbox } from '@/components/ui/checkbox';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { cn } from '@/lib/utils';
import type { RunSortField, RunSortOrder } from '@/lib/validation/runs.schema';
import { type GroupedRow, groupData, toggleGroupExpansion } from '../lib/grouping';
import type { GroupingOption, RunView } from '../types';
import { GroupRow } from './group-row';

/** The order the list is in, or `null` for the server's default (newest first). */
export type RunsSort = { field: RunSortField; order: RunSortOrder } | null;

/**
 * What a column needs beyond its cell: how to align it, and nothing else.
 *
 * Sortability is not here — a column is sortable exactly when its id is one of the
 * server's allowlisted sort fields, which is a property of the id itself.
 */
interface RunsColumnMeta {
  align?: 'right';
}

// Only what this table uses. No sorted, filtered, grouped or paginated row model is
// registered: the server does all four, so the core row model renders the page it sent,
// in the order it sent it. `columnSizingFeature` supplies the numeric widths the fixed
// table layout below applies; it replaces three `setTimeout`s and a `window.resize`
// listener that measured the DOM and wrote widths back into it.
const features = tableFeatures({
  rowSelectionFeature,
  rowSortingFeature,
  columnSizingFeature,
  columnMeta: {} as RunsColumnMeta,
});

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

export function formatDate(date: Date | undefined): string {
  if (!date || Number.isNaN(date.getTime())) return '--';
  return date.toISOString().slice(0, 16).replace('T', ' ');
}

/**
 * Elapsed time as hours, or as days and hours once it passes a day.
 *
 * The column exists because most runs arrive as a CSV of elapsed hours and have no
 * absolute start or end at all: their Start Time and End Time cells are honestly empty,
 * and how long the run lasted is the thing the reader was looking for in them.
 *
 * Days start at 24 h, not 48: the old threshold printed a day-and-a-half run as `36.0 h`
 * beside a two-day one as `2 d`, so two adjacent rows measured the same quantity in
 * different units and neither could be read against the other (#538).
 */
export function formatDuration(hours: number | undefined): string {
  if (hours === undefined || !Number.isFinite(hours)) return '--';
  if (hours < 1) return `${hours.toFixed(2)} h`;
  if (hours < 24) return `${hours.toFixed(1)} h`;
  const days = Math.floor(hours / 24);
  const remainder = Math.round(hours - days * 24);
  // 47.6 h is 1 d and 23.6 h; rounding the remainder on its own would print `1 d 24 h`.
  if (remainder === 24) return `${days + 1} d`;
  return remainder === 0 ? `${days} d` : `${days} d ${remainder} h`;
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

/** A run cell's value, or the em-dash-free placeholder the table has always used. */
function orDash(value: string | number | undefined | null): string {
  return value === undefined || value === null || value === '' ? '--' : String(value);
}

const NUMERIC_CELL = 'text-right font-mono tabular-nums';

const columns = helper.columns([
  helper.display({
    id: 'select',
    size: 44,
    minSize: 44,
    header: () => null,
    cell: () => null,
  }),
  helper.accessor((row) => row.data?.name, {
    id: 'name',
    header: 'Name',
    size: 240,
    minSize: 160,
    cell: ({ row }) => {
      const run = row.original.data;
      if (!run) return null;
      return (
        <Link
          href={`/runs/${run.id}`}
          // No prefetch. There is no loading.tsx above /runs/[id], so Next prefetches the
          // whole RSC payload for every row that scrolls into view — one page of results
          // fired ten of them at once and the origin shed three with a 503. A run page is
          // opened one at a time and its data is fetched client-side anyway, so the
          // speculative render buys nothing.
          prefetch={false}
          className="font-medium text-primary underline-offset-4 hover:underline"
          onClick={(event) => event.stopPropagation()}
        >
          {run.name}
        </Link>
      );
    },
  }),
  helper.accessor((row) => row.data?.status, {
    id: 'status',
    header: 'Status',
    size: 130,
    minSize: 110,
    cell: ({ row }) => {
      const status = row.original.data?.status;
      return status ? <StatusBadge status={status} className="text-xs" /> : null;
    },
  }),
  helper.accessor((row) => row.data?.startTime, {
    id: 'start_time',
    header: 'Start Time',
    size: 150,
    minSize: 130,
    cell: ({ row }) => formatDate(row.original.data?.startTime),
  }),
  helper.accessor((row) => row.data?.endTime, {
    id: 'end_time',
    header: 'End Time',
    size: 150,
    minSize: 130,
    cell: ({ row }) => formatDate(row.original.data?.endTime),
  }),
  helper.accessor((row) => row.data?.durationHours, {
    id: 'duration_hours',
    header: 'Duration',
    size: 110,
    minSize: 100,
    meta: { align: 'right' },
    cell: ({ row }) => formatDuration(row.original.data?.durationHours),
  }),
  helper.accessor((row) => row.data?.createdAt, {
    id: 'created_at',
    header: 'Created At',
    size: 150,
    minSize: 130,
    cell: ({ row }) => formatDate(row.original.data?.createdAt),
  }),
  helper.accessor((row) => row.data?.program, {
    id: 'program',
    header: 'Program',
    size: 130,
    minSize: 110,
    cell: ({ row }) => orDash(row.original.data?.program),
  }),
  helper.accessor((row) => row.data?.site, {
    id: 'site',
    header: 'Site',
    size: 110,
    minSize: 90,
    cell: ({ row }) => orDash(row.original.data?.site),
  }),
  helper.accessor((row) => row.data?.scaleL, {
    id: 'scale_l',
    header: 'Scale (L)',
    size: 110,
    minSize: 90,
    meta: { align: 'right' },
    cell: ({ row }) => orDash(row.original.data?.scaleL),
  }),
]);

/** Row heights, as classes rather than the pixel options a canvas grid needed. */
const DENSITY_ROW_CLASS = {
  compact: 'h-7',
  comfortable: 'h-[38px]',
} as const;
const DENSITY_HEAD_CLASS = {
  compact: 'h-[30px]',
  comfortable: 'h-10',
} as const;

const ARIA_SORT = { asc: 'ascending', desc: 'descending' } as const;

interface RunsTableProps {
  runs: RunView[];
  loading?: boolean;
  onRowClick?: (run: RunView) => void;
  selectedRunIds?: Set<string>;
  onSelectionChange: (selectedIds: Set<string>) => void;
  groupBy: GroupingOption;
  density?: 'comfortable' | 'compact';
  /** Experiment names by id, for the group headers when grouping by experiment. */
  experimentNames?: ReadonlyMap<string, string>;
  /** The order the server applied, or `null` for its default. */
  sort?: RunsSort;
  /** Absent, the headers are plain text: there is nowhere for a sort to be recorded. */
  onSortChange?: (sort: RunsSort) => void;
}

export function RunsTable({
  runs,
  loading = false,
  onRowClick,
  selectedRunIds = new Set(),
  onSelectionChange,
  groupBy,
  density = 'comfortable',
  experimentNames,
  sort = null,
  onSortChange,
}: RunsTableProps) {
  // Expansion is the table's own business: it is a view state of the rows on screen, not
  // something the server or the URL has an opinion about.
  const [openGroups, setOpenGroups] = useState<Set<string>>(() => new Set());
  const toggleGroup = useCallback(
    (groupKey: string) => setOpenGroups((previous) => toggleGroupExpansion(previous, groupKey)),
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

  // TanStack's `rowSelection` is the visible page only; the workspace-wide set lives in
  // `useRunsSelection`, which is why a selection survives paging (#463). Every write goes
  // back out through `mergeVisibleSelection` so rows the reader cannot see are untouched.
  const rowSelection = useMemo(() => {
    const selection: RowSelectionState = {};
    for (const runId of pageRunIds) {
      if (selectedRunIds.has(runId)) selection[`run-${runId}`] = true;
    }
    return selection;
  }, [pageRunIds, selectedRunIds]);

  const sorting = useMemo<SortingState>(
    () => (sort ? [{ id: sort.field, desc: sort.order === 'desc' }] : []),
    [sort]
  );

  const onSortingChange = useCallback(
    (updater: Updater<SortingState>) => {
      if (!onSortChange) return;
      const next = typeof updater === 'function' ? updater(sorting) : updater;
      const [first]: (ColumnSort | undefined)[] = next;
      if (!first || !SORT_FIELDS.has(first.id)) {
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
    // The server sorts and pages; the table renders what arrived. Without a sorted or
    // paginated row model these flags are belt and braces, but they are also the contract
    // a future reader needs to see before adding one.
    manualSorting: true,
    enableSorting: Boolean(onSortChange),
    // First click ascending, then descending, then back to the server's default order.
    sortDescFirst: false,
    enableMultiSort: false,
    enableRowSelection: (row: Row<typeof features, GroupedRow>) => row.original.rowType === 'data',
    enableSubRowSelection: false,
    state: { sorting, rowSelection },
    onSortingChange,
    onRowSelectionChange,
  });

  const rows = table.getRowModel().rows;
  const columnCount = table.getAllLeafColumns().length;
  const rowClass = DENSITY_ROW_CLASS[density];
  const allSelected = pageRunIds.length > 0 && pageRunIds.every((id) => selectedRunIds.has(id));
  const someSelected = !allSelected && pageRunIds.some((id) => selectedRunIds.has(id));

  const renderDataRow = (row: Row<typeof features, GroupedRow>) => {
    const run = row.original.data;
    if (!run) return null;
    return (
      <TableRow
        key={row.id}
        id={`runs-row-${run.id}`}
        data-state={row.getIsSelected() ? 'selected' : undefined}
        className={rowClass}
        onClick={() => onRowClick?.(run)}
      >
        <TableCell className="px-2 py-0">
          <Checkbox
            aria-label={`Select ${run.name}`}
            checked={row.getIsSelected()}
            onCheckedChange={(checked) => row.toggleSelected(checked === true)}
            onClick={(event) => event.stopPropagation()}
          />
        </TableCell>
        {row
          .getAllCells()
          .slice(1)
          .map((cell) => (
            <TableCell
              key={cell.id}
              className={cn(
                'overflow-hidden text-ellipsis px-2 py-0',
                cell.column.columnDef.meta?.align === 'right' && NUMERIC_CELL
              )}
            >
              <table.FlexRender cell={cell} />
            </TableCell>
          ))}
      </TableRow>
    );
  };

  return (
    <Table
      aria-label="Run library"
      aria-busy={loading}
      containerClassName="h-full overflow-auto rounded-md border"
      // Fixed layout plus a minimum width is the whole sizing story: columns keep the
      // widths the model gives them, and a narrow viewport scrolls the table inside its
      // own box instead of scrolling the page.
      className="table-fixed"
      style={{ minWidth: table.getTotalSize() }}
    >
      <TableHeader>
        {table.getHeaderGroups().map((headerGroup) => (
          <TableRow key={headerGroup.id}>
            {headerGroup.headers.map((header) => {
              const column = header.column;
              const sorted = column.getCanSort() ? column.getIsSorted() : false;
              const SortIcon =
                sorted === 'asc'
                  ? IconSortAscending
                  : sorted === 'desc'
                    ? IconSortDescending
                    : IconArrowsSort;
              return (
                <TableHead
                  key={header.id}
                  scope="col"
                  aria-sort={
                    column.getCanSort() ? (sorted ? ARIA_SORT[sorted] : 'none') : undefined
                  }
                  style={{ width: header.getSize() }}
                  className={cn(
                    DENSITY_HEAD_CLASS[density],
                    'sticky top-0 z-10 bg-background px-2',
                    // Sticky cells in a collapsed-border table lose their bottom rule, so
                    // the header's own rule is drawn inside it.
                    'shadow-[inset_0_-1px_0_var(--border)]',
                    column.columnDef.meta?.align === 'right' && 'text-right'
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
                      onCheckedChange={(checked) => table.toggleAllRowsSelected(checked === true)}
                    />
                  ) : column.getCanSort() ? (
                    <button
                      type="button"
                      onClick={column.getToggleSortingHandler()}
                      className={cn(
                        'inline-flex w-full items-center gap-1 rounded-sm outline-none',
                        'hover:text-primary focus-visible:ring-ring/50 focus-visible:ring-[3px]',
                        column.columnDef.meta?.align === 'right' && 'justify-end'
                      )}
                    >
                      <table.FlexRender header={header} />
                      <SortIcon
                        aria-hidden="true"
                        className={cn(
                          'size-3.5 shrink-0',
                          sorted ? 'text-primary' : 'text-muted-foreground/60'
                        )}
                      />
                    </button>
                  ) : (
                    <table.FlexRender header={header} />
                  )}
                </TableHead>
              );
            })}
          </TableRow>
        ))}
      </TableHeader>
      {groupBy === 'none' ? (
        <TableBody>
          {rows.length === 0 ? (
            <TableRow>
              <TableCell colSpan={columnCount}>
                <EmptyState
                  icon={IconDatabase}
                  title="No runs found"
                  description="This page of the run library has nothing to list."
                />
              </TableCell>
            </TableRow>
          ) : (
            rows.map(renderDataRow)
          )}
        </TableBody>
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
    </Table>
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
 * `grouping.ts` emits a group row followed by its (expanded) data rows, which is what a
 * canvas grid with one row per array entry needed. A real `<table>` wants one `<tbody>` per
 * group so the group's toggle has a single element to name in `aria-controls`, in both the
 * expanded and the collapsed state.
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
