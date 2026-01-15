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

// Register only the required AG Grid modules (same as bioprocess-grid)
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
  selectedRunIds?: Set<string>; // Currently not used in this component but passed from parent
  onSelectionChange: (selectedIds: Set<string>) => void;
  groupBy: GroupingOption;
  density?: 'comfortable' | 'compact';
}

// Custom cell renderer for expandable measurements
function MeasurementCellRenderer({ data, colDef }: ICellRendererParams) {
  if (!data || !colDef?.field) return null;

  // Handle group rows
  if (data.rowType === 'group') return null;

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

// Status badge renderer
function StatusCellRenderer({ data }: ICellRendererParams) {
  const status = data?.data?.status;
  return <Badge className={cn('text-xs', getStatusColor(status))}>{status}</Badge>;
}

function getMeasurementLatestValue(params: ValueGetterParams, code: string) {
  if (params.data?.rowType !== 'data') {
    return null;
  }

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

  // Group toggle handler
  const onToggleGroup = useCallback((groupKey: string) => {
    setExpandedGroups((prev) => toggleGroupExpansion(prev, groupKey));
    // Ensure columns fit after expansion state change
    setTimeout(() => {
      if (gridRef.current?.api) {
        gridRef.current.api.sizeColumnsToFit();
      }
    }, 50);
  }, []);

  // Auto-size columns function (now mainly for initialization)
  const autoSizeColumns = useCallback(() => {
    if (gridRef.current?.api) {
      // With flex columns, we mainly just ensure proper sizing on load
      gridRef.current.api.sizeColumnsToFit();
    }
  }, []);

  // Grid ready handler
  const onGridReady = useCallback(() => {
    // Size columns to fit after initial render
    setTimeout(() => {
      autoSizeColumns();
    }, 100);
  }, [autoSizeColumns]);

  // Size columns to fit when window resizes
  useEffect(() => {
    const onResize = () => {
      autoSizeColumns();
    };
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, [autoSizeColumns]);

  // Define column definitions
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
        valueGetter: (params: ValueGetterParams) => {
          if (params.data?.rowType !== 'data') {
            return null;
          }
          return params.data?.data?.runNumber ?? null;
        },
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
        valueGetter: (params: ValueGetterParams) => {
          if (params.data?.rowType !== 'data') {
            return null;
          }
          return params.data?.data?.status ?? null;
        },
        cellRenderer: (params: ICellRendererParams) => {
          if (params.data?.rowType === 'group') return null;
          return <StatusCellRenderer {...params} />;
        },
      },
      {
        field: 'duration',
        headerName: 'Duration',
        flex: 1.1,
        minWidth: 100,
        valueGetter: (params: ValueGetterParams) => {
          if (params.data?.rowType !== 'data') {
            return null;
          }
          const duration = params.data?.data?.duration;
          if (!duration) {
            return null;
          }

          return (duration.days * 24 + duration.hours) * 60 + duration.minutes;
        },
        cellRenderer: (params: ICellRendererParams) => {
          if (params.data?.rowType === 'group') return null;
          const duration = params.data?.data?.duration;
          if (!duration) return '--';
          return formatDuration(duration);
        },
      },
      {
        field: 'cellLine',
        headerName: 'Cell Line',
        flex: 1,
        minWidth: 100,
        valueGetter: (params: ValueGetterParams) => {
          if (params.data?.rowType !== 'data') {
            return null;
          }
          return params.data?.data?.cellLine ?? null;
        },
        cellRenderer: (params: ICellRendererParams) => {
          if (params.data?.rowType === 'group') return null;
          return params.data?.data?.cellLine || '';
        },
      },
      {
        field: 'vesselVolume',
        headerName: 'Volume',
        flex: 0.8,
        minWidth: 80,
        valueGetter: (params: ValueGetterParams) => {
          if (params.data?.rowType !== 'data') {
            return null;
          }
          return params.data?.data?.vesselVolume ?? null;
        },
        cellRenderer: (params: ICellRendererParams) => {
          if (params.data?.rowType === 'group') return null;
          const volume = params.data?.data?.vesselVolume;
          return volume ? `${volume}L` : '';
        },
      },
      {
        field: 'processControl',
        headerName: 'Control',
        flex: 1.1,
        minWidth: 110,
        valueGetter: (params: ValueGetterParams) => {
          if (params.data?.rowType !== 'data') {
            return null;
          }
          return params.data?.data?.processControl ?? null;
        },
        cellRenderer: (params: ICellRendererParams) => {
          if (params.data?.rowType === 'group') return null;
          const value = params.data?.data?.processControl;
          if (!value) return '';
          return value.charAt(0).toUpperCase() + value.slice(1).replace('_', '-');
        },
      },
    ];

    // Add measurement columns dynamically
    // In real implementation, this would be configurable
    const measurementCols: ColDef[] = [
      {
        field: 'measurement_od_600',
        headerName: 'OD600',
        flex: 0.9,
        minWidth: 85,
        valueGetter: (params: ValueGetterParams) => getMeasurementLatestValue(params, 'od_600'),
        cellRenderer: MeasurementCellRenderer,
      },
      {
        field: 'measurement_do',
        headerName: 'DO (%)',
        flex: 0.9,
        minWidth: 85,
        valueGetter: (params: ValueGetterParams) => getMeasurementLatestValue(params, 'do'),
        cellRenderer: MeasurementCellRenderer,
      },
      {
        field: 'measurement_ph',
        headerName: 'pH',
        flex: 0.8,
        minWidth: 75,
        valueGetter: (params: ValueGetterParams) => getMeasurementLatestValue(params, 'ph'),
        cellRenderer: MeasurementCellRenderer,
      },
      {
        field: 'measurement_glucose',
        headerName: 'Glucose',
        flex: 0.9,
        minWidth: 85,
        valueGetter: (params: ValueGetterParams) => getMeasurementLatestValue(params, 'glucose'),
        cellRenderer: MeasurementCellRenderer,
      },
      {
        field: 'measurement_product_concentration',
        headerName: 'Titer',
        flex: 0.9,
        minWidth: 85,
        valueGetter: (params: ValueGetterParams) =>
          getMeasurementLatestValue(params, 'product_concentration'),
        cellRenderer: MeasurementCellRenderer,
      },
    ];

    return [...baseCols, ...measurementCols];
  }, [onToggleGroup]);

  // Row grouping implemented with client-side data transformation
  // Groups are rendered as special header rows with expand/collapse functionality

  // Grid options
  const defaultColDef = useMemo(
    () => ({
      sortable: true,
      filter: true,
      resizable: true,
      suppressHeaderMenuButton: true,
    }),
    []
  );

  // Selection change handler
  const onSelectionChanged = useCallback(() => {
    const selectedNodes = gridRef.current?.api?.getSelectedNodes() || [];
    const selectedIds = new Set(
      selectedNodes
        .filter((node) => node.data?.rowType === 'data' && node.data?.data?.id)
        .map((node) => node.data.data.id)
    );
    onSelectionChange(selectedIds);
  }, [onSelectionChange]);

  // Transform data for grouping
  const displayData = useMemo(() => {
    return groupData(runs, groupBy, expandedGroups);
  }, [runs, groupBy, expandedGroups]);

  // Size columns to fit when groupBy changes (not on every expand/collapse)
  useEffect(() => {
    if (gridRef.current?.api) {
      // Small delay to ensure data has been transformed and rendered
      setTimeout(() => {
        autoSizeColumns();
      }, 100);
    }
  }, [autoSizeColumns]);

  // Theme configuration following bioprocess-grid pattern
  const lightTheme = themeBalham;
  const darkTheme = themeBalham.withPart(colorSchemeDark);
  const themeClass = resolvedTheme === 'dark' ? darkTheme : lightTheme;

  // Compute a responsive height: fill viewport minus approximate chrome
  // Toolbar + paddings ~ 160-220px depending on selection bar/filters.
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

  // Default pagination size based on viewport height
  const defaultPageSize = viewportHeight >= 1200 ? 50 : viewportHeight >= 900 ? 20 : 10;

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
        paginationPageSize={defaultPageSize}
        paginationPageSizeSelector={[10, 20, 50, 100]}
        paginationAutoPageSize={false}
      />
    </div>
  );
}
