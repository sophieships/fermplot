'use client';

import {
  CellStyleModule,
  ClientSideRowModelModule,
  type ColDef,
  ColumnAutoSizeModule,
  colorSchemeDark,
  DateFilterModule,
  ExternalFilterModule,
  type ICellRendererParams,
  ModuleRegistry,
  NumberFilterModule,
  RowApiModule,
  RowSelectionModule,
  type RowSelectionOptions,
  RowStyleModule,
  type SelectionChangedEvent,
  type SelectionColumnDef,
  TextFilterModule,
  TooltipModule,
  themeBalham,
  ValidationModule,
  type ValueGetterParams,
} from 'ag-grid-community';
import type { AgGridReact as AgGridReactType } from 'ag-grid-react';
import { AgGridReact } from 'ag-grid-react';
import Link from 'next/link';
import { useTheme } from 'next-themes';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Badge } from '@/components/ui/badge';
import { runStatusMeta } from '@/lib/status';
import { cn } from '@/lib/utils';
import { type GroupedRow, groupData, toggleGroupExpansion } from '../lib/grouping';
import type { GroupingOption, RunView } from '../types';
import { GroupHeaderRenderer } from './group-header-renderer';

ModuleRegistry.registerModules([
  ClientSideRowModelModule,
  ValidationModule,
  CellStyleModule,
  TextFilterModule,
  NumberFilterModule,
  DateFilterModule,
  ExternalFilterModule,
  RowStyleModule,
  TooltipModule,
  RowApiModule,
  RowSelectionModule,
  ColumnAutoSizeModule,
]);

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
}

function isDataRow(params: { data?: { rowType?: string } }): boolean {
  return params.data?.rowType === 'data';
}

function getRunField<T>(params: ValueGetterParams, field: keyof RunView): T | null {
  if (!isDataRow(params)) return null;
  return (params.data?.data?.[field] as T) ?? null;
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

function StatusCellRenderer({ data }: ICellRendererParams) {
  const status = data?.data?.status;
  if (!status) return null;
  const meta = runStatusMeta(status);
  return (
    <Badge
      variant="outline"
      className={cn(
        'text-xs',
        meta.textClass,
        meta.bgClass,
        meta.border === 'dashed' ? 'border-dashed border-current/45' : 'border-current/25'
      )}
    >
      {meta.label}
    </Badge>
  );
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

export function RunsTable({
  runs,
  loading = false,
  onRowClick,
  selectedRunIds = new Set(),
  onSelectionChange,
  groupBy,
  density = 'comfortable',
  experimentNames,
}: RunsTableProps) {
  const { resolvedTheme } = useTheme();
  const gridRef = useRef<AgGridReactType>(null);
  const [expandedGroups, setExpandedGroups] = useState<Set<string>>(new Set());

  const onToggleGroup = useCallback((groupKey: string) => {
    setExpandedGroups((prev) => toggleGroupExpansion(prev, groupKey));
    setTimeout(() => gridRef.current?.api?.sizeColumnsToFit(), 50);
  }, []);

  const autoSizeColumns = useCallback(() => {
    gridRef.current?.api?.sizeColumnsToFit();
  }, []);

  const onGridReady = useCallback(() => {
    setTimeout(autoSizeColumns, 100);
  }, [autoSizeColumns]);

  useEffect(() => {
    window.addEventListener('resize', autoSizeColumns);
    return () => window.removeEventListener('resize', autoSizeColumns);
  }, [autoSizeColumns]);

  const columnDefs = useMemo<ColDef[]>(
    () => [
      {
        field: 'name',
        headerName: 'Name',
        flex: 2.5,
        minWidth: 140,
        cellClass: 'font-medium',
        valueGetter: (params) => getRunField<string>(params, 'name'),
        cellRenderer: (params: ICellRendererParams) => {
          if (params.data?.rowType === 'group') {
            return <GroupHeaderRenderer {...params} onToggleGroup={onToggleGroup} />;
          }
          const run = params.data?.data;
          if (!run?.id) return run?.name || '';
          return (
            <Link
              href={`/runs/${run.id}`}
              // No prefetch. There is no loading.tsx above /runs/[id], so Next
              // prefetches the whole RSC payload for every row that scrolls
              // into view — one page of results fired ten of them at once and
              // the origin shed three with a 503. A run page is opened one at a
              // time and its data is fetched client-side anyway, so the
              // speculative render buys nothing.
              prefetch={false}
              className="text-primary underline-offset-4 hover:underline"
              onClick={(e) => e.stopPropagation()}
            >
              {run.name}
            </Link>
          );
        },
      },
      {
        field: 'status',
        headerName: 'Status',
        flex: 1,
        minWidth: 100,
        valueGetter: (params) => getRunField<string>(params, 'status'),
        cellRenderer: (params: ICellRendererParams) =>
          isDataRow(params) ? <StatusCellRenderer {...params} /> : null,
      },
      {
        field: 'startTime',
        headerName: 'Start Time',
        flex: 1.5,
        minWidth: 130,
        valueGetter: (params) => getRunField<Date>(params, 'startTime'),
        cellRenderer: (params: ICellRendererParams) => {
          if (!isDataRow(params)) return null;
          return formatDate(params.data?.data?.startTime);
        },
      },
      {
        field: 'endTime',
        headerName: 'End Time',
        flex: 1.5,
        minWidth: 130,
        valueGetter: (params) => getRunField<Date>(params, 'endTime'),
        cellRenderer: (params: ICellRendererParams) => {
          if (!isDataRow(params)) return null;
          return formatDate(params.data?.data?.endTime);
        },
      },
      {
        field: 'durationHours',
        headerName: 'Duration',
        flex: 1,
        minWidth: 100,
        valueGetter: (params) => getRunField<number>(params, 'durationHours'),
        cellRenderer: (params: ICellRendererParams) => {
          if (!isDataRow(params)) return null;
          return formatDuration(params.data?.data?.durationHours);
        },
      },
      {
        field: 'createdAt',
        headerName: 'Created At',
        flex: 1.5,
        minWidth: 130,
        valueGetter: (params) => getRunField<Date>(params, 'createdAt'),
        cellRenderer: (params: ICellRendererParams) => {
          if (!isDataRow(params)) return null;
          return formatDate(params.data?.data?.createdAt);
        },
      },
      {
        field: 'program',
        headerName: 'Program',
        flex: 1.2,
        minWidth: 110,
        valueGetter: (params) => getRunField<string>(params, 'program'),
        cellRenderer: (params: ICellRendererParams) => {
          if (!isDataRow(params)) return null;
          return params.data?.data?.program || '--';
        },
      },
      {
        field: 'site',
        headerName: 'Site',
        flex: 1,
        minWidth: 90,
        valueGetter: (params) => getRunField<string>(params, 'site'),
        cellRenderer: (params: ICellRendererParams) => {
          if (!isDataRow(params)) return null;
          return params.data?.data?.site || '--';
        },
      },
      {
        field: 'scaleL',
        headerName: 'Scale (L)',
        flex: 0.8,
        minWidth: 90,
        valueGetter: (params) => getRunField<number>(params, 'scaleL'),
        cellRenderer: (params: ICellRendererParams) => {
          if (!isDataRow(params)) return null;
          return params.data?.data?.scaleL ?? '--';
        },
      },
    ],
    [onToggleGroup]
  );

  const defaultColDef = useMemo(
    () => ({
      sortable: false,
      filter: false,
      resizable: true,
      suppressHeaderMenuButton: true,
    }),
    []
  );

  const selectionColumnDef = useMemo<SelectionColumnDef>(
    () => ({
      width: 50,
      pinned: 'left',
      resizable: false,
      suppressSizeToFit: true,
      suppressHeaderMenuButton: false,
    }),
    []
  );

  const rowSelection = useMemo<RowSelectionOptions<GroupedRow>>(
    () => ({
      mode: 'multiRow',
      checkboxes: (params) => params.data?.rowType === 'data',
      headerCheckbox: true,
      hideDisabledCheckboxes: true,
      isRowSelectable: (node) => node.data?.rowType === 'data',
      enableClickSelection: false,
    }),
    []
  );

  const onSelectionChanged = useCallback(
    (event?: SelectionChangedEvent<GroupedRow>) => {
      const selectedNodes = event?.selectedNodes ?? gridRef.current?.api?.getSelectedNodes() ?? [];
      const selectedIds = new Set(
        selectedNodes
          .filter((node) => node.data?.rowType === 'data' && node.data?.data?.id)
          .map((node) => node.data.data.id)
      );
      const representedIds = new Set<string>();
      gridRef.current?.api?.forEachNode((node) => {
        if (node.data?.rowType === 'data') {
          representedIds.add(node.data.data.id);
        }
      });
      onSelectionChange(mergeVisibleSelection(selectedIds, representedIds, selectedRunIds));
    },
    [onSelectionChange, selectedRunIds]
  );

  const displayData = useMemo(
    () => groupData(runs, groupBy, expandedGroups, experimentNames),
    [runs, groupBy, expandedGroups, experimentNames]
  );

  const syncSelection = useCallback(() => {
    gridRef.current?.api?.forEachNode((node) => {
      const runId = node.data?.rowType === 'data' ? node.data.data.id : null;
      node.setSelected(Boolean(runId && selectedRunIds.has(runId)));
    });
  }, [selectedRunIds]);

  useEffect(() => {
    if (gridRef.current?.api) {
      setTimeout(autoSizeColumns, 100);
    }
  }, [autoSizeColumns]);

  useEffect(() => {
    syncSelection();
  }, [syncSelection]);

  const themeClass = resolvedTheme === 'dark' ? themeBalham.withPart(colorSchemeDark) : themeBalham;

  const rowHeight = density === 'compact' ? 28 : 38;
  const headerHeight = density === 'compact' ? 30 : 40;

  return (
    // Fills whatever box the page gives it. It used to measure the window and subtract a
    // constant 220px for the chrome above, which was wrong the moment that chrome changed
    // height -- expanding the run filters pushed the pagination off the screen.
    <div className="ag-theme-balham h-full min-h-[360px] w-full">
      <AgGridReact
        ref={gridRef}
        theme={themeClass}
        rowData={displayData}
        columnDefs={columnDefs}
        defaultColDef={defaultColDef}
        animateRows={true}
        loading={loading}
        onGridReady={onGridReady}
        onRowDataUpdated={syncSelection}
        rowHeight={rowHeight}
        headerHeight={headerHeight}
        loadingOverlayComponent={() => <div>Loading runs...</div>}
        noRowsOverlayComponent={() => <div>No runs found</div>}
        onRowClicked={(event) => {
          if (event.data?.rowType === 'data' && event.data?.data && onRowClick) {
            onRowClick(event.data.data);
          }
        }}
        rowSelection={rowSelection}
        selectionColumnDef={selectionColumnDef}
        onSelectionChanged={onSelectionChanged}
        getRowId={(params) =>
          params.data.rowType === 'data'
            ? `run-${params.data.data.id}`
            : `group-${params.data.groupKey}`
        }
      />
    </div>
  );
}
