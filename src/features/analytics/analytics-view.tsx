import { BioprocessGrid } from "@/features/analytics/components/bioprocess-grid";
import { Chart } from "@/features/analytics/components/bioprocess-chart-echarts";
import { fetchBioprocessGridData, fetchBioprocessChartData } from "@/features/analytics/lib/data";
import { GridSkeleton, ChartSkeleton } from './analytics-view-skeleton';
import { Suspense } from 'react';

// Async component for the grid that fetches data
async function BioprocessGridWithData() {
  const bioprocessData = await fetchBioprocessGridData();
  return <BioprocessGrid rowData={bioprocessData} />;
}

// Async component for the chart that fetches data
async function BioprocessChartWithData() {
  const bioprocessData = await fetchBioprocessChartData();
  return <Chart data={bioprocessData} />;
}

export default async function AnalyticsView() {
  return (
    <div className="container mx-auto py-4">
      <h1 className="text-2xl font-bold mb-4">Bioprocess Overview</h1>
      
      <Suspense fallback={<GridSkeleton />}>
        <div className="mb-8">
          <h2 className="text-xl font-semibold mb-2">Process Data Grid</h2>
          <BioprocessGridWithData />
        </div>
      </Suspense>
      
      <Suspense fallback={<ChartSkeleton />}>
        <div>
          <h2 className="text-xl font-semibold mb-4">Batch Comparison Chart</h2>
          <BioprocessChartWithData />
        </div>
      </Suspense>
    </div>
  );
}