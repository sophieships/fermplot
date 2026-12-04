'use client';

import { IconAlertCircle, IconPlus } from '@tabler/icons-react';
import { Link } from '@tanstack/react-router';
import { useState } from 'react';
import { toast } from 'sonner';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { TablePagination } from '@/components/table-pagination';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog';
import { Button } from '@/components/ui/button';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import type { Metric } from '@/lib/api/endpoints/metrics';
import { isNetworkError } from '@/lib/api/errors';
import { getApiErrorMessage } from '@/lib/error-utils';
import { useMetricMutations } from '../hooks/use-metric-mutations';
import { METRIC_LIBRARY_PAGE_SIZE, useMetrics } from '../hooks/use-metrics';
import { useMetricsAdmin } from '../hooks/use-metrics-admin';
import { MetricDetailPanel } from './metric-detail-panel';
import { MetricForm } from './metric-form';
import { MetricsEmptyState } from './metrics-empty-state';
import { MetricsFilters } from './metrics-filters';
import { MetricsList } from './metrics-list';
import { MetricsSkeleton } from './metrics-skeleton';
import { SpeciesList } from './species-list';

function MetricsHeader(): React.ReactElement {
  return (
    <PageHeader
      className="mb-4"
      title="Metrics"
      actions={
        <Button asChild variant="outline" size="sm">
          <Link to="/data-library">Back to data library</Link>
        </Button>
      }
    />
  );
}

function EmptySelectionState() {
  return (
    <div className="flex h-full items-center justify-center text-center">
      <h3 className="text-lg font-semibold text-muted-foreground">Select a metric</h3>
    </div>
  );
}

export function MetricsPage() {
  const [selectedMetricCode, setSelectedMetricCode] = useState<string | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [editingMetric, setEditingMetric] = useState<Metric | undefined>(undefined);
  const [internalSearchQuery, setInternalSearchQuery] = useState('');
  const [deletingCode, setDeletingCode] = useState<string | null>(null);
  const { isAdmin, isLoading: authLoading } = useMetricsAdmin();

  const {
    sortedGroups,
    total,
    offset,
    setOffset,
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

  const confirmDelete = (code: string) => {
    deleteMutation.mutate(code, {
      onSuccess: () => {
        if (selectedMetricCode === code) setSelectedMetricCode(null);
      },
    });
    setDeletingCode(null);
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
          <Button
            onClick={() => {
              refetch().catch((failure: unknown) => toast.error(getApiErrorMessage(failure)));
            }}
          >
            Try again
          </Button>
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
        <Tabs defaultValue="metrics" className="min-h-0 flex-1 gap-4">
          <TabsList>
            <TabsTrigger value="metrics">Metrics</TabsTrigger>
            <TabsTrigger value="species">Species</TabsTrigger>
          </TabsList>
          <TabsContent value="metrics" className="flex min-h-0 gap-4">
            <div className="w-80 flex-shrink-0 overflow-hidden rounded-lg border bg-card">
              <div className="flex h-full flex-col">
                {isAdmin && (
                  <div className="flex justify-end border-b p-4">
                    <Button size="sm" onClick={() => openForm()}>
                      <IconPlus className="mr-1 h-4 w-4" />
                      New
                    </Button>
                  </div>
                )}
                <div className="flex min-h-0 flex-1 flex-col gap-4 p-4">
                  <MetricsFilters
                    searchQuery={internalSearchQuery}
                    onSearchChange={handleSearchChange}
                    showAdminFilters={isAdmin}
                    includeInactive={includeInactive}
                    includeUnreviewed={includeUnreviewed}
                    onIncludeInactiveChange={setIncludeInactive}
                    onIncludeUnreviewedChange={setIncludeUnreviewed}
                  />
                  <div className="min-h-0 flex-1">
                    {hasGroups ? (
                      <MetricsList
                        groups={sortedGroups}
                        selectedMetricCode={selectedMetricCode}
                        onSelectMetric={setSelectedMetricCode}
                      />
                    ) : (
                      <MetricsEmptyState
                        searchQuery={internalSearchQuery}
                        filtered={isAdmin && !includeUnreviewed}
                        onReset={handleResetSearch}
                      />
                    )}
                  </div>
                  <TablePagination
                    offset={offset}
                    limit={METRIC_LIBRARY_PAGE_SIZE}
                    total={total}
                    onOffsetChange={setOffset}
                    label="Metric pages"
                  />
                </div>
              </div>
            </div>

            <div className="flex-1 overflow-auto rounded-lg border bg-card">
              {selectedMetricCode ? (
                <MetricDetailPanel
                  metricCode={selectedMetricCode}
                  onEdit={openForm}
                  onDelete={setDeletingCode}
                  onReview={(code) => reviewMutation.mutate(code)}
                  isReviewing={reviewMutation.isPending}
                  canManage={isAdmin}
                />
              ) : (
                <EmptySelectionState />
              )}
            </div>
          </TabsContent>
          <TabsContent value="species" className="flex min-h-0 flex-col">
            <SpeciesList />
          </TabsContent>
        </Tabs>
      </PageContainer>

      <AlertDialog
        open={deletingCode !== null}
        onOpenChange={(open) => !open && setDeletingCode(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete {deletingCode}?</AlertDialogTitle>
            <AlertDialogDescription>
              It becomes inactive and leaves the list unless Include inactive is on.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                if (deletingCode) confirmDelete(deletingCode);
              }}
            >
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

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
