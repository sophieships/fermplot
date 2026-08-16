import { AsyncBoundary } from '@/components/async-error-boundary';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { AnalysisSection } from '@/features/analytics/components/analysis-section';
import { AnalyticsSummary } from '@/features/analytics/components/analytics-summary';
import { LazyBioprocessRealtimeChart } from '@/features/analytics/components/lazy-bioprocess-widgets';
import { ChartSkeleton } from './analytics-view-skeleton';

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
            ? 'Real-time analysis of your uploaded bioprocess data'
            : 'Workspace totals, the analyses you have run, and how your runs break down'}
        </p>
      </div>

      {fileId && (
        <>
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                Uploaded Data Analysis
                <span className="text-sm font-normal text-muted-foreground">
                  (Real-time from backend)
                </span>
              </CardTitle>
              <CardDescription>
                Interactive visualization of your uploaded CSV file with multi-frequency bioprocess
                data
              </CardDescription>
            </CardHeader>
            <CardContent>
              <AsyncBoundary errorFallbackName="Realtime Chart" fallback={<ChartSkeleton />}>
                <LazyBioprocessRealtimeChart fileId={fileId} />
              </AsyncBoundary>
            </CardContent>
          </Card>

          <AnalysisSection fileId={fileId} />
        </>
      )}

      <AnalyticsSummary />
    </div>
  );
}
