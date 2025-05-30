import { BioprocessGrid } from "@/features/analytics/components/bioprocess-grid";
import { Chart } from "@/features/analytics/components/bioprocess-chart-echarts";
import { SummaryMetrics } from "@/features/analytics/components/summary-metrics";
import { RecentActivity } from "@/features/analytics/components/recent-activity";
import { fetchBioprocessGridData, fetchBioprocessChartData } from "@/features/analytics/lib/data";
import { GridSkeleton, ChartSkeleton } from './analytics-view-skeleton';
import { Suspense } from 'react';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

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
    <div className="container mx-auto p-6 space-y-8">
      <div className="space-y-2">
        <h1 className="text-3xl font-bold tracking-tight">Bioprocess Analytics</h1>
        <p className="text-muted-foreground">
          Monitor and analyze your bioprocess performance across all batches
        </p>
      </div>
      
      <Suspense fallback={
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-5 gap-4 mb-8">
          {[...Array(5)].map((_, i) => (
            <Card key={i}>
              <CardHeader className="pb-2">
                <div className="h-4 bg-muted rounded animate-pulse" />
              </CardHeader>
              <CardContent>
                <div className="h-8 bg-muted rounded animate-pulse" />
              </CardContent>
            </Card>
          ))}
        </div>
      }>
        <SummaryMetrics />
      </Suspense>
      
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-8">
        <Card className="xl:col-span-2">
          <CardHeader>
            <CardTitle>Batch Comparison</CardTitle>
            <CardDescription>
              Compare key metrics across all bioprocess batches
            </CardDescription>
          </CardHeader>
          <CardContent>
            <Suspense fallback={<ChartSkeleton />}>
              <BioprocessChartWithData />
            </Suspense>
          </CardContent>
        </Card>
        
        <Card>
          <CardHeader>
            <CardTitle>Recent Activity</CardTitle>
            <CardDescription>
              Latest batch updates and status changes
            </CardDescription>
          </CardHeader>
          <CardContent>
            <Suspense fallback={
              <div className="space-y-4">
                {[...Array(4)].map((_, i) => (
                  <div key={i} className="flex items-center space-x-4">
                    <div className="h-2 w-2 bg-muted rounded-full animate-pulse" />
                    <div className="space-y-1 flex-1">
                      <div className="h-4 bg-muted rounded animate-pulse" />
                      <div className="h-3 bg-muted rounded animate-pulse w-2/3" />
                    </div>
                  </div>
                ))}
              </div>
            }>
              <RecentActivity />
            </Suspense>
          </CardContent>
        </Card>
      </div>
      
      <Card>
        <CardHeader>
          <CardTitle>Process Data</CardTitle>
          <CardDescription>
            Detailed view of all bioprocess batches with filtering and sorting capabilities
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Suspense fallback={<GridSkeleton />}>
            <BioprocessGridWithData />
          </Suspense>
        </CardContent>
      </Card>
    </div>
  );
}