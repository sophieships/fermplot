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

interface RunsTableProps {
  runs: Run[];
  loading?: boolean;
  onRowClick?: (run: Run) => void;
  selectedRunIds: Set<string>;
  onSelectionChange: (selectedIds: Set<string>) => void;
}

// Custom cell renderer for expandable measurements
function MeasurementCellRenderer({ data, colDef }: ICellRendererParams) {
  if (!data || !colDef?.field) return null;

  const measurementCode = colDef.field.replace('measurement_', '');
  const measurement = data.measurements?.find((m: { code: string }) => m.code === measurementCode);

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
  onSelectionChange
}: RunsTableProps) {
  const { resolvedTheme } = useTheme();
  const gridRef = useRef<any>(null);
  const [currentPage, setCurrentPage] = useState(0);

  // Define column definitions
  const columnDefs = useMemo<ColDef[]>(() => {
    const baseCols: ColDef[] = [
      {
        field: 'selection',
        headerCheckboxSelection: true,
        checkboxSelection: true,
        width: 50,
        headerName: '',
        pinned: 'left',
        suppressHeaderMenuButton: false
      },
      {
        field: 'runNumber',
        headerName: 'Run',
        width: 130,
        cellClass: 'font-medium'
      },
      {
        field: 'status',
        headerName: 'Status',
        width: 110,
        cellRenderer: StatusCellRenderer
      },
      {
        field: 'duration',
        headerName: 'Duration',
        width: 120,
        valueFormatter: (params: ValueFormatterParams) => {
          if (!params.value) return '--';
          return formatDuration(params.value);
        }
      },
      {
        field: 'cellLine',
        headerName: 'Cell Line',
        width: 110
      },
      {
        field: 'vesselVolume',
        headerName: 'Volume',
        width: 90,
        valueFormatter: (params: ValueFormatterParams) => `${params.value}L`
      },
      {
        field: 'processControl',
        headerName: 'Control',
        width: 120,
        valueFormatter: (params: ValueFormatterParams) => {
          const value = params.value as string;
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
  }, []);

  // Note: Row grouping is disabled as it requires AG Grid Enterprise
  // Grouping functionality can be re-implemented with client-side filtering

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
    const selectedIds = new Set(selectedNodes.map((node: any) => node.data.id));
    onSelectionChange(selectedIds);
  }, [onSelectionChange]);

  // Pagination change handler
  const onPaginationChanged = useCallback(() => {
    const currentPage = gridRef.current?.api?.paginationGetCurrentPage() || 0;
    setCurrentPage(currentPage);
  }, []);

  // Theme configuration following bioprocess-grid pattern
  const lightTheme = themeBalham;
  const darkTheme = themeBalham.withPart(colorSchemeDark);
  const themeClass = resolvedTheme === 'dark' ? darkTheme : lightTheme;

  return (
    <div className="ag-theme-balham h-[600px] w-full">
      <AgGridReact
        ref={gridRef}
        theme={themeClass}
        rowData={runs}
        columnDefs={columnDefs}
        defaultColDef={defaultColDef}
        animateRows={true}
        loading={loading}
        loadingOverlayComponent={() => <div>Loading runs...</div>}
        noRowsOverlayComponent={() => <div>No runs found</div>}
        onRowClicked={(event) => onRowClick?.(event.data)}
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