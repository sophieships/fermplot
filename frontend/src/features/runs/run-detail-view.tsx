import { getRouteApi, useNavigate } from '@tanstack/react-router';
import { usePublishBreadcrumbTitle } from '@/components/breadcrumb-title-provider';
import { DatasetCitation } from '@/components/dataset-citation';
import { LoadError } from '@/components/load-error';
import { Notes } from '@/components/notes/notes';
import { PageContainer } from '@/components/page-container';
import { ScaleScope } from '@/components/scale-columns';
import { ArchivedRunBanner } from '@/features/runs/components/archived-run-banner';
import { RunDetailSkeleton, RunNotFound } from '@/features/runs/components/run-detail-states';
import { RunHeader } from '@/features/runs/components/run-header';
import { RunTabs } from '@/features/runs/components/run-tabs';
import { SeedTrain } from '@/features/runs/components/seed-train';
import { useRunDetail } from '@/features/runs/hooks/use-run-detail';
import { useRunEvents } from '@/features/runs/hooks/use-run-events';
import { useRunTab } from '@/features/runs/hooks/use-run-tab';
import { landingRunTab } from '@/features/runs/lib/run-detail-tabs';
import { RunStatus } from '@/lib/run-status';
import { useCurrentUser } from '@/providers/auth-provider';

const runRoute = getRouteApi('/_dashboard/runs/$id');

export default function RunDetailView() {
  const runId = runRoute.useParams({ select: (params) => params.id });
  const navigate = useNavigate();
  const { principal } = useCurrentUser();
  const workspaceRole = principal?.active_workspace?.role;

  const { run, loading, notFound, error, reload, refreshData } = useRunDetail(runId);
  const { activeTab, selectTab } = useRunTab(runId, run?.id === runId ? landingRunTab(run) : null);
  // Read on every tab, not only Data: the tab strip prints the count.
  const chartEvents = useRunEvents(runId, {
    enabled: run !== null,
    dataRevision: run?.data_revision,
  });

  usePublishBreadcrumbTitle(run?.name ?? null);

  if (loading) {
    return (
      <PageContainer>
        <RunDetailSkeleton />
      </PageContainer>
    );
  }

  if (notFound) {
    return (
      <PageContainer>
        <RunNotFound />
      </PageContainer>
    );
  }

  if (error) {
    return (
      <PageContainer>
        <LoadError error={error} onRetry={reload} />
      </PageContainer>
    );
  }

  if (!run) {
    return (
      <PageContainer>
        <RunDetailSkeleton />
      </PageContainer>
    );
  }

  return (
    <ScaleScope key={runId}>
      <PageContainer className="min-w-0 space-y-4" data-testid="run-detail-page">
        <RunHeader
          run={run}
          workspaceRole={workspaceRole}
          onArchived={() => void navigate({ to: '/runs' })}
        />
        <DatasetCitation citation={run.dataset_citation} />
        {run.replacing_file && (
          <div role="status">
            A file is being replaced. Calculations use the other files until import finishes.
          </div>
        )}
        <SeedTrain key={runId} runId={runId} />

        {run.status === RunStatus.ARCHIVED && (
          <ArchivedRunBanner run={run} workspaceRole={workspaceRole} />
        )}

        {chartEvents.error && (
          <LoadError error={chartEvents.error} onRetry={() => void chartEvents.refetch()} />
        )}

        <Notes subject="run" id={runId} run={run}>
          <RunTabs
            run={run}
            activeTab={activeTab}
            workspaceRole={workspaceRole}
            onTabChange={selectTab}
            events={chartEvents.data}
            onRunDataChanged={refreshData}
          />
        </Notes>
      </PageContainer>
    </ScaleScope>
  );
}
