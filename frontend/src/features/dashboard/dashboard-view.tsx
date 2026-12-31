import { DatasetCitation } from '@/components/dataset-citation';
import { FeatureErrorBoundary } from '@/components/feature-error-boundary';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { RunsOnboarding } from '@/components/runs-onboarding';
import { ExperimentsOverview } from '@/features/dashboard/components/experiments-overview';
import { NeedsAttention } from '@/features/dashboard/components/needs-attention';
import { RecentActivity } from '@/features/dashboard/components/recent-activity';
import { useCurrentUser } from '@/providers/auth-provider';
import { useWorkspaceRunFacets } from './hooks/use-dashboard-data';

export default function DashboardView() {
  const workspace = useCurrentUser().principal?.active_workspace;
  const runs = useWorkspaceRunFacets();
  const citation = workspace?.dataset_citation;
  return (
    <PageContainer className="space-y-4">
      <PageHeader title={workspace?.dataset_citation ? workspace.name : 'Dashboard'} />
      <DatasetCitation citation={citation} />
      {runs.isSuccess && !runs.isFetching && runs.data.total === 0 && <RunsOnboarding />}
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
