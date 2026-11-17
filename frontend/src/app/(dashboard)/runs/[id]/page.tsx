'use client';

import { useParams, useRouter } from 'next/navigation';
import { Suspense } from 'react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { getApiErrorMessage } from '@/lib/error-utils';
import { usePublishBreadcrumbTitle } from '@/components/breadcrumb-title-provider';
import { LoadError } from '@/components/load-error';
import { PageContainer } from '@/components/page-container';
import { ArchivedRunBanner } from '@/features/runs/components/archived-run-banner';
import { RunDetailSkeleton, RunNotFound } from '@/features/runs/components/run-detail-states';
import { RunHeader } from '@/features/runs/components/run-header';
import { RunTabs } from '@/features/runs/components/run-tabs';
import { useRunDetail } from '@/features/runs/hooks/use-run-detail';
import { useRunEvents } from '@/features/runs/hooks/use-run-events';
import { useRunTab } from '@/features/runs/hooks/use-run-tab';
import { landingRunTab } from '@/features/runs/lib/run-detail-tabs';
import { RunStatus } from '@/lib/run-status';
import { useCurrentUser } from '@/providers/auth-provider';

function RunDetailContent() {
  const params = useParams<{ id: string }>();
  const runId = params.id;
  const router = useRouter();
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
        <LoadError message={error} onRetry={reload} />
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
    <PageContainer className="min-w-0 space-y-4" data-testid="run-detail-page">
      <RunHeader
        run={run}
        workspaceRole={workspaceRole}
        onArchived={() => router.push('/runs')}
      />

      {run.status === RunStatus.ARCHIVED && (
        <ArchivedRunBanner run={run} workspaceRole={workspaceRole} />
      )}

      {chartEvents.error && (
        <Alert variant="error" className="flex items-center gap-3">
          <AlertDescription className="flex-1">
            {`Could not load events: ${getApiErrorMessage(chartEvents.error)}`}
          </AlertDescription>
          <Button variant="outline" size="sm" onClick={() => void chartEvents.refetch()}>
            Retry
          </Button>
        </Alert>
      )}

      <RunTabs
        run={run}
        activeTab={activeTab}
        onTabChange={selectTab}
        events={chartEvents.data}
        onRunDataChanged={refreshData}
      />
    </PageContainer>
  );
}

export default function RunDetailPage() {
  // useSearchParams needs a Suspense boundary above it; the run detail body is what waits.
  return (
    <Suspense
      fallback={
        <PageContainer>
          <RunDetailSkeleton />
        </PageContainer>
      }
    >
      <RunDetailContent />
    </Suspense>
  );
}
