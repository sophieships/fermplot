"use client";

import React from 'react';
import { AgGridReact } from 'ag-grid-react';
import { ModuleRegistry, AllCommunityModule } from 'ag-grid-community';
import { ColDef } from 'ag-grid-community';
import { themeBalham } from 'ag-grid-community';
import { colorSchemeDark } from 'ag-grid-community';
import { useTheme } from 'next-themes';
import { BioprocessRow } from '../app/bioprocess-data';

ModuleRegistry.registerModules([AllCommunityModule]);

interface BioprocessGridProps {
  rowData: BioprocessRow[];
}

export function BioprocessGrid({ rowData }: BioprocessGridProps) {
  const { resolvedTheme } = useTheme();
  
  const columnDefs: ColDef<BioprocessRow>[] = [
    { field: 'batchId', headerName: 'Batch ID' },
    { field: 'status', headerName: 'Status' },
    { field: 'scale', headerName: 'Scale' },
    { 
      field: 'startTime', 
      headerName: 'Start Time',
      valueFormatter: params => params.value ? new Date(params.value).toLocaleString() : ''
    },
    { 
      field: 'endTime', 
      headerName: 'End Time',
      valueFormatter: params => params.value ? new Date(params.value).toLocaleString() : ''
    },
    { field: 'initialSubstrateConcentration', headerName: 'Initial Substrate (g/L)' },
    { field: 'finalProductYield', headerName: 'Final Yield (g/L)' },
    { field: 'peakCellDensity', headerName: 'Peak Cell Density (OD600)' }
  ];

  const defaultColDef: ColDef = {
    flex: 1,
    minWidth: 150,
    sortable: true,
    filter: true,
  };

  
  const lightTheme = themeBalham;
  const darkTheme = themeBalham.withPart(colorSchemeDark);
  const themeClass = resolvedTheme === 'dark' ? darkTheme : lightTheme;

  return (
    <div style={{ height: 500, width: '100%' }}>
      <AgGridReact
        theme={themeClass}
        rowData={rowData}
        columnDefs={columnDefs}
        defaultColDef={defaultColDef}
      />
    </div>
  );
}
