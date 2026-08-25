import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { AnalyticsSummary } from '@/features/analytics/components/analytics-summary';

export default async function AnalyticsView() {
  return (
    <PageContainer className="space-y-8">
      <PageHeader
        title="Bioprocess Analytics"
        description="Workspace totals, the analyses you have run, and how your runs break down."
      />

      <AnalyticsSummary />
    </PageContainer>
  );
}
