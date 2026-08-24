'use client';

import { IconAlertCircle, IconPlus } from '@tabler/icons-react';
import Link from 'next/link';
import { useState } from 'react';
import { PageContainer } from '@/components/page-container';
import { Button } from '@/components/ui/button';
import { isNetworkError } from '@/lib/api/errors';
import type { Metric } from '@/lib/validation/metrics.schema';
import { useMetricMutations } from '../hooks/use-metric-mutations';
import { useMetrics } from '../hooks/use-metrics';
import { useMetricsAdmin } from '../hooks/use-metrics-admin';
import { MetricDetailPanel } from './metric-detail-panel';
import { MetricForm } from './metric-form';
import { MetricsEmptyState } from './metrics-empty-state';
import { MetricsList } from './metrics-list';
import { MetricsSkeleton } from './metrics-skeleton';

/**
 * The page heading.
 *
 * The route had none: it opened straight into two cards butted against both viewport
 * edges, with nothing naming the page or saying what the catalog is for. It is reachable
 * from the nav now, which makes the missing title the first thing a visitor notices.
 */
function MetricsHeader(): React.ReactElement {
  return (
    <div className="mb-4 flex flex-wrap items-start justify-between gap-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Metrics</h1>
        <p className="text-muted-foreground mt-1 text-sm">
          The vocabulary uploaded columns are mapped onto. Every metric here can be assigned to a
          column on a run&rsquo;s Mappings tab.
        </p>
      </div>
      <Button asChild variant="outline" size="sm">
        <Link href="/data-library">Back to Data Library</Link>
      </Button>
    </div>
  );
}

function EmptySelectionState() {
  return (
    <div className="flex h-full items-center justify-center text-center">
      <div className="space-y-2">
        <h3 className="text-lg font-semibold text-muted-foreground">Select a metric</h3>
        <p className="text-sm text-muted-foreground">
          Choose a metric from the list to view its details
        </p>
      </div>
    </div>
  );
}

export function MetricsPage() {
  const [selectedMetricCode, setSelectedMetricCode] = useState<string | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [editingMetric, setEditingMetric] = useState<Metric | undefined>(undefined);
  const [internalSearchQuery, setInternalSearchQuery] = useState('');
  const { isAdmin, isLoading: authLoading } = useMetricsAdmin();

  const {
    sortedGroups,
    isLoading,
    isError,
    error,
    setSearchQuery,
    refetch,
    includeInactive,
    setIncludeInactive,
    includeUnreviewed,
    setIncludeUnreviewed,
  } = useMetrics({ isAdmin });

  const { delete: deleteMutation, review: reviewMutation } = useMetricMutations();

  const handleSearchChange = (query: string) => {
    setInternalSearchQuery(query);
    setSearchQuery(query);
  };

  const handleResetSearch = () => {
    setInternalSearchQuery('');
    setSearchQuery('');
  };

  const openForm = (metric?: Metric) => {
    setEditingMetric(metric);
    setFormOpen(true);
  };

  const handleDelete = async (code: string) => {
    if (!confirm(`Are you sure you want to delete the metric "${code}"?`)) return;

    await deleteMutation.mutateAsync(code);
    if (selectedMetricCode === code) {
      setSelectedMetricCode(null);
    }
  };

  const handleFormSuccess = () => {
    setFormOpen(false);
    setEditingMetric(undefined);
  };

  if (isError) {
    return (
      <PageContainer className="flex min-h-[60vh] items-center justify-center">
        <div className="text-center space-y-4">
          <IconAlertCircle className="h-12 w-12 text-destructive mx-auto" />
          <h2 className="text-lg font-semibold">Failed to load metrics</h2>
          <p className="text-sm text-muted-foreground max-w-md">
            {isNetworkError(error)
              ? 'Please check your internet connection.'
              : 'There was a problem loading the metric library.'}
          </p>
          <Button onClick={() => refetch()}>Try Again</Button>
        </div>
      </PageContainer>
    );
  }

  if (isLoading || authLoading) {
    return (
      <PageContainer fill>
        <MetricsHeader />
        <div className="flex min-h-0 flex-1 gap-4">
          <div className="w-80 flex-shrink-0">
            <MetricsSkeleton />
          </div>
          <div className="flex-1" />
        </div>
      </PageContainer>
    );
  }

  const hasGroups = sortedGroups.length > 0;

  return (
    <>
      <PageContainer fill>
        <MetricsHeader />
        {/* The two panels share the height the shell hands the page; each scrolls its own
            body rather than the window. */}
        <div className="flex min-h-0 flex-1 gap-4">
          <div className="w-80 flex-shrink-0 overflow-hidden rounded-lg border bg-card">
            <div className="flex h-full flex-col">
              <div className="flex items-center justify-between border-b p-4">
                <h2 className="font-semibold">Metrics</h2>
                {isAdmin && (
                  <Button size="sm" onClick={() => openForm()}>
                    <IconPlus className="mr-1 h-4 w-4" />
                    New
                  </Button>
                )}
              </div>
              <div className="flex-1 overflow-hidden p-4">
                {hasGroups ? (
                  <MetricsList
                    groups={sortedGroups}
                    selectedMetricCode={selectedMetricCode}
                    onSelectMetric={setSelectedMetricCode}
                    searchQuery={internalSearchQuery}
                    onSearchChange={handleSearchChange}
                    showAdminFilters={isAdmin}
                    includeInactive={includeInactive}
                    includeUnreviewed={includeUnreviewed}
                    onIncludeInactiveChange={setIncludeInactive}
                    onIncludeUnreviewedChange={setIncludeUnreviewed}
                  />
                ) : (
                  <MetricsEmptyState
                    searchQuery={internalSearchQuery}
                    onReset={handleResetSearch}
                  />
                )}
              </div>
            </div>
          </div>

          <div className="flex-1 overflow-auto rounded-lg border bg-card">
            {selectedMetricCode ? (
              <MetricDetailPanel
                metricCode={selectedMetricCode}
                onEdit={openForm}
                onDelete={handleDelete}
                onReview={(code) => reviewMutation.mutate(code)}
                isReviewing={reviewMutation.isPending}
                canManage={isAdmin}
              />
            ) : (
              <EmptySelectionState />
            )}
          </div>
        </div>
      </PageContainer>

      {isAdmin && (
        <MetricForm
          open={formOpen}
          onOpenChange={setFormOpen}
          editingMetric={editingMetric}
          onSuccess={handleFormSuccess}
        />
      )}
    </>
  );
}
