"use client";

import { Badge } from '@/components/ui/badge';
import { cn } from '@/lib/utils';
import { IconChevronRight } from '@tabler/icons-react';
import {
    CellStyleModule,
    ClientSideRowModelModule,
    ColDef,
    colorSchemeDark,
    ColumnAutoSizeModule,
    DateFilterModule,
    ExternalFilterModule,
    ICellRendererParams,
    ModuleRegistry,
    NumberFilterModule,
    PaginationModule,
    RowSelectionModule,
    RowStyleModule,
    TextFilterModule,
    themeBalham,
    TooltipModule,
    ValidationModule
} from 'ag-grid-community';
import type { AgGridReact as AgGridReactType } from 'ag-grid-react';
import { AgGridReact } from 'ag-grid-react';
import { useTheme } from 'next-themes';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { groupData, toggleGroupExpansion } from '../lib/grouping';
import { formatDuration, getStatusColor } from '../lib/mock-data';
import { GroupingOption, Run } from '../types';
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
  ColumnAutoSizeModule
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
  const measurement = runData.measurements?.find((m: { code: string }) => m.code === measurementCode);

  if (!measurement) return <span className="text-gray-400">--</span>;

  const hasSubMeasurements = measurement.subMeasurements && measurement.subMeasurements.length > 0;

  return (
    <div className="flex items-center gap-1">
      {hasSubMeasurements && (
        <IconChevronRight className="h-3 w-3 text-gray-400" />
      )}
      <span>
        {measurement.latestValue?.toFixed(2)} {measurement.unit}
      </span>
    </div>
  );
}

// Status badge renderer
function StatusCellRenderer({ value }: ICellRendererParams) {
  return (
    <Badge className={cn("text-xs", getStatusColor(value))}>
      {value}
    </Badge>
  );
}

export function RunsTable({
  runs,
  loading = false,
  onRowClick,
  onSelectionChange,
  groupBy,
  density = 'comfortable'
}: RunsTableProps) {
  const { resolvedTheme } = useTheme();
  const gridRef = useRef<AgGridReactType>(null);
  const [expandedGroups, setExpandedGroups] = useState<Set<string>>(new Set());

  // Group toggle handler
  const onToggleGroup = useCallback((groupKey: string) => {
    setExpandedGroups(prev => toggleGroupExpansion(prev, groupKey));
    // Auto-size after expansion state change
    setTimeout(() => {
      if (gridRef.current?.api) {
        const textColumns = ['runNumber', 'status', 'cellLine', 'processControl'];
        gridRef.current.api.autoSizeColumns(textColumns);
      }
    }, 50);
  }, []);

  // Auto-size text columns function
  const autoSizeTextColumns = useCallback(() => {
    if (gridRef.current?.api) {
      const textColumns = ['runNumber', 'status', 'cellLine', 'processControl'];
      gridRef.current.api.autoSizeColumns(textColumns);
    }
  }, []);

  // Grid ready handler
  const onGridReady = useCallback(() => {
    // Auto-size columns after initial render
    setTimeout(() => {
      autoSizeTextColumns();
    }, 100);
  }, [autoSizeTextColumns]);

  // Auto-size key text columns when window resizes
  useEffect(() => {
    const onResize = () => {
      autoSizeTextColumns();
    };
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, [autoSizeTextColumns]);

  // Define column definitions
  const columnDefs = useMemo<ColDef[]>(() => {
    const baseCols: ColDef[] = [
      {
        field: 'selection',
        headerCheckboxSelection: true,
        checkboxSelection: (params: ICellRendererParams) => params.data?.rowType !== 'group',
        width: 50,
        headerName: '',
        pinned: 'left',
        suppressHeaderMenuButton: false
      },
      {
        field: 'runNumber',
        headerName: 'Run',
        minWidth: 130,
        cellClass: 'font-medium',
        cellRenderer: (params: ICellRendererParams) => {
          if (params.data?.rowType === 'group') {
            return <GroupHeaderRenderer data={params.data} onToggleGroup={onToggleGroup} />;
          }
          return params.data?.data?.runNumber || '';
        }
      },
      {
        field: 'status',
        headerName: 'Status',
        width: 110,
        cellRenderer: (params: ICellRendererParams) => {
          if (params.data?.rowType === 'group') return null;
          return <StatusCellRenderer value={params.data?.data?.status} />;
        }
      },
      {
        field: 'duration',
        headerName: 'Duration',
        width: 120,
        cellRenderer: (params: ICellRendererParams) => {
          if (params.data?.rowType === 'group') return null;
          const duration = params.data?.data?.duration;
          if (!duration) return '--';
          return formatDuration(duration);
        }
      },
      {
        field: 'cellLine',
        headerName: 'Cell Line',
        width: 110,
        cellRenderer: (params: ICellRendererParams) => {
          if (params.data?.rowType === 'group') return null;
          return params.data?.data?.cellLine || '';
        }
      },
      {
        field: 'vesselVolume',
        headerName: 'Volume',
        width: 90,
        cellRenderer: (params: ICellRendererParams) => {
          if (params.data?.rowType === 'group') return null;
          const volume = params.data?.data?.vesselVolume;
          return volume ? `${volume}L` : '';
        }
      },
      {
        field: 'processControl',
        headerName: 'Control',
        width: 120,
        cellRenderer: (params: ICellRendererParams) => {
          if (params.data?.rowType === 'group') return null;
          const value = params.data?.data?.processControl;
          if (!value) return '';
          return value.charAt(0).toUpperCase() + value.slice(1).replace('_', '-');
        }
      }
    ];

    // Add measurement columns dynamically
    // In real implementation, this would be configurable
    const measurementCols: ColDef[] = [
      {
        field: 'measurement_od_600',
        headerName: 'OD600',
        width: 100,
        cellRenderer: MeasurementCellRenderer
      },
      {
        field: 'measurement_do',
        headerName: 'DO (%)',
        width: 100,
        cellRenderer: MeasurementCellRenderer
      },
      {
        field: 'measurement_ph',
        headerName: 'pH',
        width: 80,
        cellRenderer: MeasurementCellRenderer
      },
      {
        field: 'measurement_glucose',
        headerName: 'Glucose',
        width: 100,
        cellRenderer: MeasurementCellRenderer
      },
      {
        field: 'measurement_product_concentration',
        headerName: 'Titer',
        width: 100,
        cellRenderer: MeasurementCellRenderer
      }
    ];

    return [...baseCols, ...measurementCols];
  }, [onToggleGroup]);

  // Row grouping implemented with client-side data transformation
  // Groups are rendered as special header rows with expand/collapse functionality

  // Grid options
  const defaultColDef = useMemo(() => ({
    sortable: true,
    filter: true,
    resizable: true,
    suppressHeaderMenuButton: true
  }), []);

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

  // Auto-size columns when groupBy changes (not on every expand/collapse)
  useEffect(() => {
    if (gridRef.current?.api) {
      // Small delay to ensure data has been transformed and rendered
      setTimeout(() => {
        autoSizeTextColumns();
      }, 100);
    }
  }, [groupBy, autoSizeTextColumns]);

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