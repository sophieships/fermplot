import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { AnalyticsSummary } from '@/features/analytics/components/analytics-summary';

export default async function AnalyticsView() {
  return (
    <PageContainer className="space-y-8">
      <PageHeader title="Bioprocess Analytics" />

      <AnalyticsSummary />
    </PageContainer>
  );
}
