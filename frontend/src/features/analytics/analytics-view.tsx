import { BioprocessGrid } from "@/features/analytics/components/bioprocess-grid";
import { Chart } from "@/features/analytics/components/bioprocess-chart-echarts";
import { BioprocessRealtimeChart } from "@/features/analytics/components/bioprocess-realtime-chart";
import { SummaryMetrics } from "@/features/analytics/components/summary-metrics";
import { RecentActivity } from "@/features/analytics/components/recent-activity";
import { AnalysisSection } from "@/features/analytics/components/analysis-section";
import { fetchBioprocessGridData, fetchBioprocessChartData } from "@/features/analytics/lib/data";
import { GridSkeleton, ChartSkeleton } from './analytics-view-skeleton';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Separator } from "@/components/ui/separator";
import { AsyncBoundary } from "@/components/async-error-boundary";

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

interface AnalyticsViewProps {
  fileId?: string;
}

export default async function AnalyticsView({ fileId }: AnalyticsViewProps) {
  return (
    <div className="container mx-auto p-6 space-y-8">
      <div className="space-y-2">
        <h1 className="text-3xl font-bold tracking-tight">Bioprocess Analytics</h1>
        <p className="text-muted-foreground">
          {fileId 
            ? "Real-time analysis of your uploaded bioprocess data with demo comparison" 
            : "Monitor and analyze your bioprocess performance across all batches"
          }
        </p>
      </div>
      
      {fileId && (
        <>
          {/* Real Data from Backend */}
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                🧬 Uploaded Data Analysis
                <span className="text-sm font-normal text-muted-foreground">
                  (Real-time from backend)
                </span>
              </CardTitle>
              <CardDescription>
                Interactive visualization of your uploaded CSV file with multi-frequency bioprocess data
              </CardDescription>
            </CardHeader>
            <CardContent>
              <BioprocessRealtimeChart fileId={fileId} />
            </CardContent>
          </Card>

          {/* Analysis Section */}
          <AnalysisSection fileId={fileId} />

          {/* Divider */}
          <div className="relative">
            <Separator />
            <div className="absolute inset-0 flex items-center justify-center">
              <span className="bg-background px-4 text-sm text-muted-foreground font-medium">
                Demo Data for Comparison
              </span>
            </div>
          </div>
        </>
      )}
      
      <AsyncBoundary 
        errorFallbackName="Summary Metrics"
        fallback={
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
        }
      >
        <SummaryMetrics />
      </AsyncBoundary>
      
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-8">
        <Card className="xl:col-span-2">
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              {fileId ? (
                <>
                  📊 Demo: Batch Comparison
                  <span className="text-sm font-normal text-muted-foreground">
                    (Sample data for comparison)
                  </span>
                </>
              ) : (
                'Batch Comparison'
              )}
            </CardTitle>
            <CardDescription>
              {fileId 
                ? "Sample visualization showing synthetic bioprocess batches for comparison with your data"
                : "Compare key metrics across all bioprocess batches"
              }
            </CardDescription>
          </CardHeader>
          <CardContent>
            <AsyncBoundary 
              errorFallbackName="Batch Comparison Chart"
              fallback={<ChartSkeleton />}
            >
              <BioprocessChartWithData />
            </AsyncBoundary>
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
            <AsyncBoundary
              errorFallbackName="Recent Activity"
              fallback={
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
              }
            >
              <RecentActivity />
            </AsyncBoundary>
          </CardContent>
        </Card>
      </div>
      
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            {fileId ? (
              <>
                🗃️ Demo: Process Data
                <span className="text-sm font-normal text-muted-foreground">
                  (Sample dataset)
                </span>
              </>
            ) : (
              'Process Data'
            )}
          </CardTitle>
          <CardDescription>
            {fileId 
              ? "Sample bioprocess dataset with filtering and sorting capabilities for comparison"
              : "Detailed view of all bioprocess batches with filtering and sorting capabilities"
            }
          </CardDescription>
        </CardHeader>
        <CardContent>
          <AsyncBoundary
            errorFallbackName="Process Data Grid"
            fallback={<GridSkeleton />}
          >
            <BioprocessGridWithData />
          </AsyncBoundary>
        </CardContent>
      </Card>
    </div>
  );
}