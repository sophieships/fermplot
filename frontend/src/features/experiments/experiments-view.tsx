'use client';

import { Suspense, useEffect, useMemo } from 'react';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import type { ExperimentsListParams } from '@/lib/api/endpoints/experiments';
import { isAccessRefusal } from '@/lib/api/errors';
import { getApiErrorMessage } from '@/lib/error-utils';
import { pluralize } from '@/lib/count-label';
import { ExperimentsNoMatches, ExperimentsOnboarding } from './components/experiments-empty-state';
import { ExperimentsSkeleton, ExperimentsTableSkeleton } from './components/experiments-skeleton';
import { ExperimentsTable } from './components/experiments-table';
import { ExperimentsToolbar } from './components/experiments-toolbar';
import { ExperimentAuthoring } from './components/experiment-authoring';
import { LibraryFooter } from './components/library-footer';
import { EXPERIMENTS_PAGE_SIZE, useExperimentList } from './hooks/use-experiment-list';
import { useExperimentsFilters } from './hooks/use-experiments-filters';

function ExperimentsViewContent() {
  const {
    filters,
    debouncedSearch,
    page,
    setSearchQuery,
    setStatus,
    setPage,
    correctPage,
    clearFilters,
    hasActiveFilters,
  } = useExperimentsFilters();
  const offset = (page - 1) * EXPERIMENTS_PAGE_SIZE;

  // `search` is `min_length=1` server-side: a blank value is a 422, not "no filter".
  const search = debouncedSearch.trim();
  const params = useMemo<ExperimentsListParams>(
    () => ({
      limit: EXPERIMENTS_PAGE_SIZE,
      offset,
      ...(search ? { search } : {}),
      ...(filters.status ? { status: filters.status } : {}),
    }),
    [filters.status, offset, search]
  );

  const query = useExperimentList(params);
  const response = isAccessRefusal(query.error) ? undefined : query.data;
  const total = response?.total ?? 0;

  useEffect(() => {
    if (!response || query.isPlaceholderData) return;
    if (response.total === 0) {
      if (page !== 1) correctPage(1);
      return;
    }
    if (response.offset < response.total) return;
    correctPage(Math.floor((response.total - 1) / EXPERIMENTS_PAGE_SIZE) + 1);
  }, [correctPage, page, query.isPlaceholderData, response]);

  const firstLoad = query.isPending;
  const errorMessage = query.error ? getApiErrorMessage(query.error) : null;
  const onboarding = Boolean(response) && total === 0 && !hasActiveFilters;
  const experiments = response?.experiments ?? [];

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-4">
      <PageHeader
        className="shrink-0"
        title="Experiments"
        actions={<ExperimentAuthoring />}
        titleProps={{
          className: 'text-[1.875rem] leading-[1.1] tracking-[-0.015em]',
        }}
      >
        <p className="text-muted-foreground mt-[7px] text-xs">
          {firstLoad ? (
            <span className="bg-muted block h-3 w-40 rounded" aria-hidden="true" />
          ) : !response ? null : onboarding ? (
            'No experiments yet in this workspace'
          ) : hasActiveFilters ? (
            <>
              <span className="font-mono tabular-nums">{total.toLocaleString('en-GB')}</span>{' '}
              {pluralize(total, 'experiment matches', 'experiments match')} these filters
            </>
          ) : (
            <>
              <span className="font-mono tabular-nums">{total.toLocaleString('en-GB')}</span>{' '}
              {pluralize(total, 'experiment')} in this workspace
            </>
          )}
        </p>
      </PageHeader>

      {errorMessage ? (
        <Alert variant="error" className="flex shrink-0 items-center gap-3">
          <AlertDescription className="flex-1">
            {response
              ? `Could not refresh the list: ${errorMessage}`
              : `Could not load experiments: ${errorMessage}`}
          </AlertDescription>
          <Button variant="outline" size="sm" onClick={() => void query.refetch()}>
            Retry
          </Button>
        </Alert>
      ) : null}

      {!onboarding ? (
        <div className="shrink-0">
          <ExperimentsToolbar
            searchQuery={filters.searchQuery}
            onSearchChange={setSearchQuery}
            status={filters.status}
            onStatusChange={setStatus}
          />
        </div>
      ) : null}

      {firstLoad && !errorMessage ? (
        <div className="min-h-0 flex-1">
          <ExperimentsTableSkeleton />
        </div>
      ) : onboarding ? (
        <ExperimentsOnboarding />
      ) : response ? (
        <div className="min-h-0 flex-1">
          {/* min-h-0: without it the flex item's automatic minimum is its content height and the
              column overflows instead of scrolling. */}
          <ExperimentsTable
            experiments={experiments}
            loading={query.isFetching}
            emptyBody={<ExperimentsNoMatches onClearFilters={clearFilters} />}
            footer={
              <LibraryFooter
                rangeStart={total === 0 ? 0 : response.offset + 1}
                rangeEnd={Math.min(response.offset + experiments.length, total)}
                total={total}
                noun={hasActiveFilters ? 'matching experiments' : 'experiments'}
                emptyLabel="No matching experiments"
                page={page}
                pageCount={Math.max(Math.ceil(total / EXPERIMENTS_PAGE_SIZE), 1)}
                pagesLabel="Experiment library pages"
                onPageChange={setPage}
              />
            }
          />
        </div>
      ) : null}
    </div>
  );
}

export default function ExperimentsView() {
  return (
    <PageContainer fill>
      {/* useSearchParams needs a Suspense boundary above it. */}
      <Suspense fallback={<ExperimentsSkeleton />}>
        <ExperimentsViewContent />
      </Suspense>
    </PageContainer>
  );
}
