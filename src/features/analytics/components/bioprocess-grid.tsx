"use client";

import React from 'react';
import { AgGridReact } from 'ag-grid-react';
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
} from 'ag-grid-community';
import { useTheme } from 'next-themes';
import { BioprocessRow } from '@/app/(dashboard)/analytics/demo-data/types';

ModuleRegistry.registerModules(
  [ClientSideRowModelModule, 
    ValidationModule, 
    CellStyleModule, 
    TextFilterModule, 
    NumberFilterModule, 
    DateFilterModule, 
    ExternalFilterModule]
  );

interface BioprocessGridProps {
  rowData: BioprocessRow[];
}

export function BioprocessGrid({ rowData }: BioprocessGridProps) {
  const { resolvedTheme } = useTheme();
  
  const columnDefs: ColDef<BioprocessRow>[] = [
    { field: 'batchId', headerName: 'Batch ID', width: 120 },
    { field: 'status', headerName: 'Status', width: 120 },
    { field: 'scale', headerName: 'Scale', width: 140 },
    { 
      field: 'startTime', 
      headerName: 'Start Time',
      width: 180,
      valueFormatter: params => params.value ? new Date(params.value).toLocaleDateString() : ''
    },
    { 
      field: 'endTime', 
      headerName: 'End Time',
      width: 180,
      valueFormatter: params => params.value ? new Date(params.value).toLocaleDateString() : 'In Progress'
    },
    { 
      field: 'initialSubstrateConcentration', 
      headerName: 'Initial Substrate (g/L)',
      width: 180,
      type: 'numericColumn'
    },
    { 
      field: 'finalProductYield', 
      headerName: 'Final Yield (g/L)',
      width: 150,
      type: 'numericColumn'
    },
    { 
      field: 'peakCellDensity', 
      headerName: 'Peak Cell Density (OD600)',
      width: 180,
      type: 'numericColumn'
    }
  ];

  const defaultColDef: ColDef = {
    sortable: true,
    filter: true,
    resizable: true,
  };

  const lightTheme = themeBalham;
  const darkTheme = themeBalham.withPart(colorSchemeDark);
  const themeClass = resolvedTheme === 'dark' ? darkTheme : lightTheme;

  return (
    <div style={{ height: 300, width: '100%' }} className="ag-theme-balham">
      <AgGridReact
        theme={themeClass}
        rowData={rowData}
        columnDefs={columnDefs}
        defaultColDef={defaultColDef}
        domLayout="autoHeight"
        suppressMenuHide={true}
        animateRows={false} // Disable animations for faster rendering
      />
    </div>
  );
}
