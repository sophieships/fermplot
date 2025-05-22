"use client"; // Important for AG-Grid and Plotly

import { BioprocessGrid } from "@/components/bioprocess-grid";
import { BioprocessPlotlyChartWrapper } from "@/components/bioprocess-plotly-chart-wrapper";
import { bioprocessData } from "@/app/bioprocess-data"; // Assuming direct import works

export default function ReportsPage() {
  return (
    <div className="container mx-auto py-4"> {/* Basic container and padding */}
      <h1 className="text-2xl font-bold mb-4">Bioprocess Overview</h1>
      
      <div className="mb-8"> {/* Margin below the grid */}
        <h2 className="text-xl font-semibold mb-2">Process Data Grid</h2>
        <BioprocessGrid rowData={bioprocessData} />
      </div>
      
      <div>
        <h2 className="text-xl font-semibold mb-2">Batch Comparison Chart</h2>
        <BioprocessPlotlyChartWrapper data={bioprocessData} />
      </div>
    </div>
  );
}