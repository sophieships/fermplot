"use client";

import dynamic from "next/dynamic";
import bioprocessDataJson from "@/app/(dashboard)/analytics/demo-data/bioprocess-data.json";
import { BioprocessRow } from "@/app/(dashboard)/analytics/demo-data/types";

const bioprocessData = bioprocessDataJson as BioprocessRow[];

// Lazy load heavy components with enhanced loading states
const BioprocessGrid = dynamic(
  () => import("@/features/analytics/components/bioprocess-grid").then((mod) => ({ default: mod.BioprocessGrid })),
  {
    ssr: false,
    loading: () => (
      <div className="h-64 bg-gray-50 dark:bg-gray-900 rounded-lg border border-gray-200 dark:border-gray-700 flex items-center justify-center">
        <div className="flex flex-col items-center space-y-3">
          <div className="w-8 h-8 border-4 border-blue-200 border-t-blue-600 rounded-full animate-spin"></div>
          <div className="text-gray-600 dark:text-gray-400 text-sm font-medium">Loading data grid...</div>
          <div className="text-gray-500 dark:text-gray-500 text-xs">Preparing bioprocess data table</div>
        </div>
      </div>
    ),
  }
);

const BioprocessPlotlyChartWrapper = dynamic(
  () => import("@/features/analytics/components/bioprocess-plotly-chart-wrapper").then((mod) => ({ default: mod.BioprocessPlotlyChartWrapper })),
  {
    ssr: false,
    loading: () => (
      <div className="h-96 bg-gray-50 dark:bg-gray-900 rounded-lg border border-gray-200 dark:border-gray-700 flex items-center justify-center">
        <div className="flex flex-col items-center space-y-3">
          <div className="w-8 h-8 border-4 border-green-200 border-t-green-600 rounded-full animate-spin"></div>
          <div className="text-gray-600 dark:text-gray-400 text-sm font-medium">Loading interactive chart...</div>
          <div className="text-gray-500 dark:text-gray-500 text-xs">Initializing Plotly visualization</div>
        </div>
      </div>
    ),
  }
);

export default function AnalyticsView() {
    return (
      <div className="container mx-auto py-4">
        <h1 className="text-2xl font-bold mb-4">Bioprocess Overview</h1>
        
        <div className="mb-8">
          <h2 className="text-xl font-semibold mb-2">Process Data Grid</h2>
          <BioprocessGrid rowData={bioprocessData} />
        </div>
        
        <div>
          <h2 className="text-xl font-semibold mb-4">Batch Comparison Chart</h2>
          <BioprocessPlotlyChartWrapper data={bioprocessData} />
        </div>
      </div>
    )
}