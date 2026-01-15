'use client';

import { IconChevronRight } from '@tabler/icons-react';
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
  PaginationModule,
  RowSelectionModule,
  RowStyleModule,
  TextFilterModule,
  TooltipModule,
  themeBalham,
  ValidationModule,
  type ValueGetterParams,
} from 'ag-grid-community';
import type { AgGridReact as AgGridReactType } from 'ag-grid-react';
import { AgGridReact } from 'ag-grid-react';
import { useTheme } from 'next-themes';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Badge } from '@/components/ui/badge';
import { cn } from '@/lib/utils';
import { groupData, toggleGroupExpansion } from '../lib/grouping';
import { formatDuration, getStatusColor } from '../lib/mock-data';
import type { GroupingOption, Run } from '../types';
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
  RowSelectionModule,
  PaginationModule,
  ColumnAutoSizeModule,
]);

interface RunsTableProps {
  runs: Run[];
  loading?: boolean;
  onRowClick?: (run: Run) => void;
  selectedRunIds?: Set<string>;
  onSelectionChange: (selectedIds: Set<string>) => void;
  groupBy: GroupingOption;
  density?: 'comfortable' | 'compact';
}

function isDataRow(params: { data?: { rowType?: string } }): boolean {
  return params.data?.rowType === 'data';
}

function getRunField<T>(params: ValueGetterParams, field: keyof Run): T | null {
  if (!isDataRow(params)) return null;
  return (params.data?.data?.[field] as T) ?? null;
}

function MeasurementCellRenderer({ data, colDef }: ICellRendererParams) {
  if (!data || !colDef?.field || data.rowType === 'group') return null;

  const runData = data.data;
  if (!runData) return null;

  const measurementCode = colDef.field.replace('measurement_', '');
  const measurement = runData.measurements?.find(
    (m: { code: string }) => m.code === measurementCode
  );

  if (!measurement) return <span className="text-gray-400">--</span>;

  const hasSubMeasurements = measurement.subMeasurements && measurement.subMeasurements.length > 0;

  return (
    <div className="flex items-center gap-1">
      {hasSubMeasurements && <IconChevronRight className="h-3 w-3 text-gray-400" />}
      <span>
        {measurement.latestValue?.toFixed(2)} {measurement.unit}
      </span>
    </div>
  );
}

function StatusCellRenderer({ data }: ICellRendererParams) {
  const status = data?.data?.status;
  return <Badge className={cn('text-xs', getStatusColor(status))}>{status}</Badge>;
}

function getMeasurementLatestValue(params: ValueGetterParams, code: string): number | null {
  if (!isDataRow(params)) return null;
  const measurement = params.data?.data?.measurements?.find(
    (m: { code: string }) => m.code === code
  );
  return measurement?.latestValue ?? null;
}

export function RunsTable({
  runs,
  loading = false,
  onRowClick,
  onSelectionChange,
  groupBy,
  density = 'comfortable',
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

  const columnDefs = useMemo<ColDef[]>(() => {
    const baseCols: ColDef[] = [
      {
        field: 'selection',
        headerCheckboxSelection: true,
        checkboxSelection: (params) => params.data?.rowType !== 'group',
        width: 50,
        headerName: '',
        pinned: 'left',
        suppressHeaderMenuButton: false,
      },
      {
        field: 'runNumber',
        headerName: 'Run',
        flex: 2.7,
        minWidth: 120,
        cellClass: 'font-medium',
        valueGetter: (params) => getRunField<string>(params, 'runNumber'),
        cellRenderer: (params: ICellRendererParams) => {
          if (params.data?.rowType === 'group') {
            return <GroupHeaderRenderer {...params} onToggleGroup={onToggleGroup} />;
          }
          return params.data?.data?.runNumber || '';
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
        field: 'duration',
        headerName: 'Duration',
        flex: 1.1,
        minWidth: 100,
        valueGetter: (params) => {
          const duration = getRunField<Run['duration']>(params, 'duration');
          if (!duration) return null;
          return (duration.days * 24 + duration.hours) * 60 + duration.minutes;
        },
        cellRenderer: (params: ICellRendererParams) => {
          if (!isDataRow(params)) return null;
          const duration = params.data?.data?.duration;
          return duration ? formatDuration(duration) : '--';
        },
      },
      {
        field: 'cellLine',
        headerName: 'Cell Line',
        flex: 1,
        minWidth: 100,
        valueGetter: (params) => getRunField<string>(params, 'cellLine'),
        cellRenderer: (params: ICellRendererParams) =>
          isDataRow(params) ? params.data?.data?.cellLine || '' : null,
      },
      {
        field: 'vesselVolume',
        headerName: 'Volume',
        flex: 0.8,
        minWidth: 80,
        valueGetter: (params) => getRunField<number>(params, 'vesselVolume'),
        cellRenderer: (params: ICellRendererParams) => {
          if (!isDataRow(params)) return null;
          const volume = params.data?.data?.vesselVolume;
          return volume ? `${volume}L` : '';
        },
      },
      {
        field: 'processControl',
        headerName: 'Control',
        flex: 1.1,
        minWidth: 110,
        valueGetter: (params) => getRunField<string>(params, 'processControl'),
        cellRenderer: (params: ICellRendererParams) => {
          if (!isDataRow(params)) return null;
          const value = params.data?.data?.processControl;
          return value ? value.charAt(0).toUpperCase() + value.slice(1).replace('_', '-') : '';
        },
      },
    ];

    const measurementConfigs = [
      { code: 'od_600', header: 'OD600', flex: 0.9, minWidth: 85 },
      { code: 'do', header: 'DO (%)', flex: 0.9, minWidth: 85 },
      { code: 'ph', header: 'pH', flex: 0.8, minWidth: 75 },
      { code: 'glucose', header: 'Glucose', flex: 0.9, minWidth: 85 },
      { code: 'product_concentration', header: 'Titer', flex: 0.9, minWidth: 85 },
    ];

    const measurementCols: ColDef[] = measurementConfigs.map(
      ({ code, header, flex, minWidth }) => ({
        field: `measurement_${code}`,
        headerName: header,
        flex,
        minWidth,
        valueGetter: (params: ValueGetterParams) => getMeasurementLatestValue(params, code),
        cellRenderer: MeasurementCellRenderer,
      })
    );

    return [...baseCols, ...measurementCols];
  }, [onToggleGroup]);

  const defaultColDef = useMemo(
    () => ({
      sortable: true,
      filter: true,
      resizable: true,
      suppressHeaderMenuButton: true,
    }),
    []
  );

  const onSelectionChanged = useCallback(() => {
    const selectedNodes = gridRef.current?.api?.getSelectedNodes() || [];
    const selectedIds = new Set(
      selectedNodes
        .filter((node) => node.data?.rowType === 'data' && node.data?.data?.id)
        .map((node) => node.data.data.id)
    );
    onSelectionChange(selectedIds);
  }, [onSelectionChange]);

  const displayData = useMemo(
    () => groupData(runs, groupBy, expandedGroups),
    [runs, groupBy, expandedGroups]
  );

  useEffect(() => {
    if (gridRef.current?.api) {
      setTimeout(autoSizeColumns, 100);
    }
  }, [autoSizeColumns]);

  const themeClass = resolvedTheme === 'dark' ? themeBalham.withPart(colorSchemeDark) : themeBalham;

  const [viewportHeight, setViewportHeight] = useState<number>(0);
  useEffect(() => {
    const updateHeight = () => setViewportHeight(window.innerHeight);
    updateHeight();
    window.addEventListener('resize', updateHeight);
    return () => window.removeEventListener('resize', updateHeight);
  }, []);

  const gridHeightPx = Math.max(360, viewportHeight - 220);
  const rowHeight = density === 'compact' ? 28 : 38;
  const headerHeight = density === 'compact' ? 30 : 40;

  function getDefaultPageSize(): number {
    if (viewportHeight >= 1200) return 50;
    if (viewportHeight >= 900) return 20;
    return 10;
  }

  return (
    <div className="ag-theme-balham w-full" style={{ height: gridHeightPx }}>
      <AgGridReact
        ref={gridRef}
        theme={themeClass}
        rowData={displayData}
        columnDefs={columnDefs}
        defaultColDef={defaultColDef}
        animateRows={true}
        loading={loading}
        onGridReady={onGridReady}
        rowHeight={rowHeight}
        headerHeight={headerHeight}
        loadingOverlayComponent={() => <div>Loading runs...</div>}
        noRowsOverlayComponent={() => <div>No runs found</div>}
        onRowClicked={(event) => {
          if (event.data?.rowType === 'data' && event.data?.data && onRowClick) {
            onRowClick(event.data.data);
          }
        }}
        rowSelection="multiple"
        onSelectionChanged={onSelectionChanged}
        suppressRowClickSelection={true}
        pagination={true}
        paginationPageSize={getDefaultPageSize()}
        paginationPageSizeSelector={[10, 20, 50, 100]}
        paginationAutoPageSize={false}
      />
    </div>
  );
}
