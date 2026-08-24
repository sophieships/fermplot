import { PageContainer } from '@/components/page-container';
import { AnalyticsSummary } from '@/features/analytics/components/analytics-summary';

export default async function AnalyticsView() {
  return (
    <PageContainer className="space-y-8">
      <div className="space-y-2">
        <h1 className="text-3xl font-bold tracking-tight">Bioprocess Analytics</h1>
        <p className="text-muted-foreground">
          Workspace totals, the analyses you have run, and how your runs break down
        </p>
      </div>

      <AnalyticsSummary />
    </PageContainer>
  );
}
