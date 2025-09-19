"use client";

import { useMemo } from 'react';
import {
  ColDef,
  ICellRendererParams,
  ValueFormatterParams,
  ModuleRegistry,
  AllCommunityModule
} from 'ag-grid-community';
import { AgGridReact } from 'ag-grid-react';

// Register AG Grid modules
ModuleRegistry.registerModules([AllCommunityModule]);
import { useTheme } from 'next-themes';
import { Badge } from '@/components/ui/badge';
import { IconChevronRight } from '@tabler/icons-react';
import { Run, GroupingOption } from '../types';
import { formatDuration, getStatusColor } from '../lib/mock-data';
import { cn } from '@/lib/utils';

interface RunsTableProps {
  runs: Run[];
  loading?: boolean;
  selectedRunIds: Set<string>;
  onSelectionChange: (selectedIds: Set<string>) => void;
  groupBy: GroupingOption;
  onRowClick?: (run: Run) => void;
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
  onSelectionChange,
  groupBy,
  onRowClick
}: RunsTableProps) {
  const { theme } = useTheme();

  // Define column definitions
  const columnDefs = useMemo<ColDef[]>(() => {
    const baseCols: ColDef[] = [
      {
        field: 'selection',
        headerCheckboxSelection: true,
        checkboxSelection: true,
        width: 50,
        pinned: 'left',
        headerName: ''
      },
      {
        field: 'runNumber',
        headerName: 'Run',
        width: 130,
        pinned: 'left',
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

  // Configure grouping based on groupBy prop
  const getGroupField = () => {
    switch (groupBy) {
      case 'experiment':
        return 'experimentName';
      case 'cellLine':
        return 'cellLine';
      case 'status':
        return 'status';
      default:
        return null;
    }
  };

  // Grid options
  const defaultColDef = useMemo(() => ({
    sortable: true,
    filter: true,
    resizable: true,
    suppressHeaderMenuButton: true
  }), []);

  // Handle selection changes
  const onSelectionChanged = (event: { api: { getSelectedNodes: () => Array<{ data: { id: string } }> } }) => {
    const selectedNodes = event.api.getSelectedNodes();
    const selectedIds = new Set(selectedNodes.map((node) => node.data.id));
    onSelectionChange(selectedIds);
  };

  // Theme class based on dark/light mode
  const gridTheme = theme === 'dark' ? 'ag-theme-balham-dark' : 'ag-theme-balham';

  return (
    <div className={cn(gridTheme, "h-[600px] w-full")}>
      <AgGridReact
        rowData={runs}
        columnDefs={columnDefs}
        defaultColDef={defaultColDef}
        rowSelection="multiple"
        onSelectionChanged={onSelectionChanged}
        groupDisplayType="singleColumn"
        animateRows={true}
        pagination={true}
        paginationPageSize={20}
        loading={loading}
        loadingOverlayComponent={() => <div>Loading runs...</div>}
        noRowsOverlayComponent={() => <div>No runs found</div>}
        onRowClicked={(event) => onRowClick?.(event.data)}
        rowGroupPanelShow="always"
        groupDefaultExpanded={1}
        autoGroupColumnDef={{
          headerName: getGroupField() ? `Grouped by ${getGroupField()}` : 'Group',
          minWidth: 250,
          cellRendererParams: {
            suppressCount: false
          }
        }}
        {...(getGroupField() && { rowGroup: [getGroupField()] })}
      />
    </div>
  );
}