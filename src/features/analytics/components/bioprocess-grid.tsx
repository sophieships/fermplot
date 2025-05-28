"use client";

import { 
  ModuleRegistry, 
  ColDef,
  ClientSideRowModelModule,
  ValidationModule,
  CellStyleModule,
  TextFilterModule,
  NumberFilterModule,
  DateFilterModule,
  ExternalFilterModule,
  themeBalham,
  colorSchemeDark,
  ICellRendererParams,
  RowStyleModule,
  TooltipModule
} from 'ag-grid-community';
import { AgGridReact } from 'ag-grid-react';
import { useTheme } from 'next-themes';
import { BioprocessRow } from '@/app/(dashboard)/analytics/demo-data/types';
import { Badge } from '@/components/ui/badge';
import { cn } from '@/lib/utils';

ModuleRegistry.registerModules(
  [ClientSideRowModelModule, 
    ValidationModule, 
    CellStyleModule, 
    TextFilterModule, 
    NumberFilterModule, 
    DateFilterModule, 
    ExternalFilterModule,
    RowStyleModule,
    TooltipModule
  ]
  );

interface BioprocessGridProps {
  rowData: BioprocessRow[];
}

// Custom cell renderer for status badges
function StatusCellRenderer(params: ICellRendererParams) {
  const status = params.value;
  
  const getStatusVariant = (status: string) => {
    switch (status) {
      case 'Completed': return 'default';
      case 'In Progress': return 'secondary';
      case 'Aborted': return 'destructive';
      default: return 'outline';
    }
  };

  const getStatusColor = (status: string) => {
    switch (status) {
      case 'Completed': return 'bg-green-100 text-green-800 dark:bg-green-900 dark:text-green-300 border-green-200 dark:border-green-800';
      case 'In Progress': return 'bg-blue-100 text-blue-800 dark:bg-blue-900 dark:text-blue-300 border-blue-200 dark:border-blue-800';
      case 'Aborted': return 'bg-red-100 text-red-800 dark:bg-red-900 dark:text-red-300 border-red-200 dark:border-red-800';
      default: return 'bg-gray-100 text-gray-800 dark:bg-gray-900 dark:text-gray-300 border-gray-200 dark:border-gray-800';
    }
  };

  return (
    <div className="flex items-center h-full">
      <Badge 
        variant="outline" 
        className={cn("text-xs font-medium", getStatusColor(status))}
      >
        {status}
      </Badge>
    </div>
  );
}

// Custom cell renderer for batch ID with emphasis
function BatchIdCellRenderer(params: ICellRendererParams) {
  return (
    <div className="flex items-center h-full">
      <span className="font-semibold text-foreground">{params.value}</span>
    </div>
  );
}

// Custom cell renderer for scale with visual indicators
function ScaleCellRenderer(params: ICellRendererParams) {
  const scale = params.value;
  const getScaleColor = (scale: string) => {
    if (scale.includes('Production')) return 'text-purple-600 dark:text-purple-400';
    if (scale.includes('Pilot')) return 'text-blue-600 dark:text-blue-400';
    return 'text-gray-600 dark:text-gray-400';
  };

  return (
    <div className="flex items-center h-full">
      <span className={cn("text-sm font-medium", getScaleColor(scale))}>
        {scale}
      </span>
    </div>
  );
}

// Custom cell renderer for numeric values with better formatting
function NumericCellRenderer(params: ICellRendererParams) {
  const value = params.value;
  if (value === 0 || value === null || value === undefined) {
    return (
      <div className="flex items-center h-full">
        <span className="text-muted-foreground">—</span>
      </div>
    );
  }
  
  return (
    <div className="flex items-center h-full">
      <span className="font-mono text-sm">{typeof value === 'number' ? value.toFixed(1) : value}</span>
    </div>
  );
}

// Custom cell renderer for dates
function DateCellRenderer(params: ICellRendererParams) {
  const value = params.value;
  if (!value) {
    return (
      <div className="flex items-center h-full">
        <span className="text-muted-foreground italic">In Progress</span>
      </div>
    );
  }
  
  const date = new Date(value);
  const formattedDate = date.toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric'
  });
  
  return (
    <div className="flex items-center h-full">
      <span className="text-sm">{formattedDate}</span>
    </div>
  );
}

export function BioprocessGrid({ rowData }: BioprocessGridProps) {
  const { resolvedTheme } = useTheme();
  
  const columnDefs: ColDef<BioprocessRow>[] = [
    { 
      field: 'batchId', 
      headerName: 'Batch ID', 
      width: 130,
      cellRenderer: BatchIdCellRenderer,
      pinned: 'left',
    },
    { 
      field: 'status', 
      headerName: 'Status', 
      width: 120,
      cellRenderer: StatusCellRenderer,
    },
    { 
      field: 'scale', 
      headerName: 'Scale', 
      width: 150,
      cellRenderer: ScaleCellRenderer,
    },
    { 
      field: 'startTime', 
      headerName: 'Start Date',
      width: 130,
      cellRenderer: DateCellRenderer,
    },
    { 
      field: 'endTime', 
      headerName: 'End Date',
      width: 130,
      cellRenderer: DateCellRenderer,
    },
    { 
      field: 'initialSubstrateConcentration', 
      headerName: 'Initial Substrate',
      width: 150,
      type: 'numericColumn',
      cellRenderer: NumericCellRenderer,
      headerTooltip: 'Initial substrate concentration (g/L)',
    },
    { 
      field: 'finalProductYield', 
      headerName: 'Final Yield',
      width: 130,
      type: 'numericColumn',
      cellRenderer: NumericCellRenderer,
      headerTooltip: 'Final product yield (g/L)',
    },
    { 
      field: 'peakCellDensity', 
      headerName: 'Peak Density',
      width: 140,
      type: 'numericColumn',
      cellRenderer: NumericCellRenderer,
      headerTooltip: 'Peak cell density (OD600)',
    }
  ];

  const defaultColDef: ColDef = {
    sortable: true,
    filter: true,
    resizable: true,
    cellStyle: {
      display: 'flex',
      alignItems: 'center',
      paddingLeft: '12px',
      paddingRight: '12px',
    },
  };

  const lightTheme = themeBalham;
  const darkTheme = themeBalham.withPart(colorSchemeDark);
  const themeClass = resolvedTheme === 'dark' ? darkTheme : lightTheme;

  const gridOptions = {
    rowHeight: 48,
    headerHeight: 44,
    suppressRowHoverHighlight: false,
    rowClass: 'hover:bg-muted/50 transition-colors',
    suppressMenuHide: true,
    animateRows: false,
    enableCellTextSelection: true,
    ensureDomOrder: true,
  };

  return (
    <div className="w-full">
      <style jsx global>{`
        .ag-theme-balham .ag-header {
          border-bottom: 1px solid hsl(var(--border));
        }
        .ag-theme-balham .ag-header-cell {
          border-right: 1px solid hsl(var(--border));
        }
        .ag-theme-balham .ag-row {
          border-bottom: 1px solid hsl(var(--border));
        }
        .ag-theme-balham .ag-cell {
          border-right: 1px solid hsl(var(--border));
        }
        .ag-theme-balham .ag-row:hover {
          background-color: hsl(var(--muted) / 0.5);
        }
        .ag-theme-balham .ag-header-cell-label {
          font-weight: 600;
          color: hsl(var(--foreground));
        }
        .ag-theme-balham .ag-root-wrapper {
          border: 1px solid hsl(var(--border));
          border-radius: 8px;
          overflow: hidden;
        }
      `}</style>
      <div className="ag-theme-balham w-full">
        <AgGridReact
          theme={themeClass}
          rowData={rowData}
          columnDefs={columnDefs}
          defaultColDef={defaultColDef}
          domLayout="autoHeight"
          {...gridOptions}
        />
      </div>
    </div>
  );
}
