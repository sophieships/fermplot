'use client';

import { useParams, useRouter } from 'next/navigation';
import { Suspense } from 'react';
import { usePublishBreadcrumbTitle } from '@/components/breadcrumb-title-provider';
import { PageContainer } from '@/components/page-container';
import { ArchivedRunBanner } from '@/features/runs/components/archived-run-banner';
import {
  RunDetailSkeleton,
  RunLoadError,
  RunNotFound,
} from '@/features/runs/components/run-detail-states';
import { RunHeader } from '@/features/runs/components/run-header';
import { RunTabs } from '@/features/runs/components/run-tabs';
import { useRunDetail } from '@/features/runs/hooks/use-run-detail';
import { useRunEvents } from '@/features/runs/hooks/use-run-events';
import { useRunTab } from '@/features/runs/hooks/use-run-tab';
import { RunStatus } from '@/features/runs/types';
import { useCurrentUser } from '@/providers/auth-provider';

function RunDetailContent() {
  const params = useParams<{ id: string }>();
  const runId = params.id;
  const router = useRouter();
  const { activeTab, selectTab } = useRunTab(runId);
  const { principal } = useCurrentUser();
  const workspaceRole = principal?.active_workspace?.role;

  const { run, loading, notFound, error, reload, setRun, dataRefreshKey, refreshData } =
    useRunDetail(runId);
  // Read on every tab now, not only Data: the same list is both the markers the panels
  // draw and the count the tab strip prints, and a count that only appears once the tab
  // has been opened is not a count.
  const chartEvents = useRunEvents(runId);

  // The header breadcrumb would otherwise show the raw run id.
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
        <RunLoadError message={error} onRetry={reload} />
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
        onRunUpdated={setRun}
        onArchived={() => router.push('/runs')}
      />

      {run.status === RunStatus.ARCHIVED && (
        <ArchivedRunBanner run={run} onRestored={setRun} workspaceRole={workspaceRole} />
      )}

      <RunTabs
        run={run}
        activeTab={activeTab}
        onTabChange={selectTab}
        events={chartEvents}
        dataRefreshKey={dataRefreshKey}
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
