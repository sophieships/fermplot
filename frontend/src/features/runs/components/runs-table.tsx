"use client";

import { useMemo, useCallback, useRef, useState } from 'react';
import {
  ColDef,
  ICellRendererParams,
  ValueFormatterParams,
  ModuleRegistry,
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
  themeBalham,
  colorSchemeDark
} from 'ag-grid-community';
import { AgGridReact } from 'ag-grid-react';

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
  PaginationModule
]);
import { useTheme } from 'next-themes';
import { Badge } from '@/components/ui/badge';
import { IconChevronRight } from '@tabler/icons-react';
import { Run } from '../types';
import { formatDuration, getStatusColor } from '../lib/mock-data';
import { cn } from '@/lib/utils';
import { GroupingOption } from '../types';
import { groupData, toggleGroupExpansion, GroupedRow } from '../lib/grouping';
import { GroupHeaderRenderer } from './group-header-renderer';

interface RunsTableProps {
  runs: Run[];
  loading?: boolean;
  onRowClick?: (run: Run) => void;
  selectedRunIds: Set<string>;
  onSelectionChange: (selectedIds: Set<string>) => void;
  groupBy: GroupingOption;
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
  selectedRunIds,
  onSelectionChange,
  groupBy
}: RunsTableProps) {
  const { resolvedTheme } = useTheme();
  const gridRef = useRef<any>(null);
  const [currentPage, setCurrentPage] = useState(0);
  const [expandedGroups, setExpandedGroups] = useState<Set<string>>(new Set());

  // Define column definitions
  const columnDefs = useMemo<ColDef[]>(() => {
    const baseCols: ColDef[] = [
      {
        field: 'selection',
        headerCheckboxSelection: true,
        checkboxSelection: (params: any) => params.data?.rowType !== 'group',
        width: 50,
        headerName: '',
        pinned: 'left',
        suppressHeaderMenuButton: false
      },
      {
        field: 'runNumber',
        headerName: 'Run',
        width: 130,
        cellClass: 'font-medium',
        cellRenderer: (params: any) => {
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
        cellRenderer: (params: any) => {
          if (params.data?.rowType === 'group') return null;
          return <StatusCellRenderer value={params.data?.data?.status} />;
        }
      },
      {
        field: 'duration',
        headerName: 'Duration',
        width: 120,
        cellRenderer: (params: any) => {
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
        cellRenderer: (params: any) => {
          if (params.data?.rowType === 'group') return null;
          return params.data?.data?.cellLine || '';
        }
      },
      {
        field: 'vesselVolume',
        headerName: 'Volume',
        width: 90,
        cellRenderer: (params: any) => {
          if (params.data?.rowType === 'group') return null;
          const volume = params.data?.data?.vesselVolume;
          return volume ? `${volume}L` : '';
        }
      },
      {
        field: 'processControl',
        headerName: 'Control',
        width: 120,
        cellRenderer: (params: any) => {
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
        .filter((node: any) => node.data?.rowType === 'data' && node.data?.data?.id)
        .map((node: any) => node.data.data.id)
    );
    onSelectionChange(selectedIds);
  }, [onSelectionChange]);

  // Pagination change handler
  const onPaginationChanged = useCallback(() => {
    const currentPage = gridRef.current?.api?.paginationGetCurrentPage() || 0;
    setCurrentPage(currentPage);
  }, []);

  // Group toggle handler
  const onToggleGroup = useCallback((groupKey: string) => {
    setExpandedGroups(prev => toggleGroupExpansion(prev, groupKey));
  }, []);

  // Transform data for grouping
  const displayData = useMemo(() => {
    return groupData(runs, groupBy, expandedGroups);
  }, [runs, groupBy, expandedGroups]);

  // Theme configuration following bioprocess-grid pattern
  const lightTheme = themeBalham;
  const darkTheme = themeBalham.withPart(colorSchemeDark);
  const themeClass = resolvedTheme === 'dark' ? darkTheme : lightTheme;

  return (
    <div className="ag-theme-balham h-[600px] w-full">
      <AgGridReact
        ref={gridRef}
        theme={themeClass}
        rowData={displayData}
        columnDefs={columnDefs}
        defaultColDef={defaultColDef}
        animateRows={true}
        loading={loading}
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
        paginationPageSize={20}
        paginationPageSizeSelector={[10, 20, 50, 100]}
        paginationAutoPageSize={false}
        onPaginationChanged={onPaginationChanged}
      />
    </div>
  );
}