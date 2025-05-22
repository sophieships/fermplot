"use client";

import React from 'react';
import { AgGridReact } from 'ag-grid-react';
import { ModuleRegistry, AllCommunityModule } from 'ag-grid-community';
import { ColDef } from 'ag-grid-community';
import { BioprocessRow } from '../app/bioprocess-data'; // Adjusted path

import 'ag-grid-community/styles/ag-theme-quartz.css';

// Register AG Grid modules
ModuleRegistry.registerModules([AllCommunityModule]);

interface BioprocessGridProps {
  rowData: BioprocessRow[];
}

export function BioprocessGrid({ rowData }: BioprocessGridProps) {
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

  return (
    <div className="ag-theme-quartz" style={{ height: 500, width: '100%' }}>
      <AgGridReact
        rowData={rowData}
        columnDefs={columnDefs}
        defaultColDef={defaultColDef}
      />
    </div>
  );
}
