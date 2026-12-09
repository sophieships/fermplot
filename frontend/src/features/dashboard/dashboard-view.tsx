import { DatasetCitation } from '@/components/dataset-citation';
import { FeatureErrorBoundary } from '@/components/feature-error-boundary';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { ExperimentsOverview } from '@/features/dashboard/components/experiments-overview';
import { NeedsAttention } from '@/features/dashboard/components/needs-attention';
import { RecentActivity } from '@/features/dashboard/components/recent-activity';
import { useCurrentUser } from '@/providers/auth-provider';

export default function DashboardView() {
  const workspace = useCurrentUser().principal?.active_workspace;
  const citation = workspace?.dataset_citation;
  return (
    <PageContainer className="space-y-4">
      <PageHeader title={workspace?.dataset_citation ? workspace.name : 'Dashboard'} />
      <DatasetCitation citation={citation} />
      <FeatureErrorBoundary featureName="Experiments" minHeightClassName="min-h-[160px]">
        <ExperimentsOverview />
      </FeatureErrorBoundary>
      <div className="grid gap-4 xl:grid-cols-2">
        <FeatureErrorBoundary featureName="Needs attention" minHeightClassName="min-h-[160px]">
          <NeedsAttention />
        </FeatureErrorBoundary>
        <FeatureErrorBoundary featureName="Recent activity" minHeightClassName="min-h-[160px]">
          <RecentActivity />
        </FeatureErrorBoundary>
      </div>
    </PageContainer>
  );
}
