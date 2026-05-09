'use client';

import { useRouter } from 'next/navigation';
import { Suspense, useCallback, useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { logError } from '@/lib/error-utils';
import type { RunSummary } from '@/lib/validation/runs.schema';
import { RunsEmptyState } from './components/runs-empty-state';
import { RunsFilters } from './components/runs-filters';
import { RunsSkeleton } from './components/runs-skeleton';
import { RunsTable } from './components/runs-table';
import { SelectionToolbar } from './components/selection-toolbar';
import { useRunsFilters } from './hooks/use-runs-filters';
import { useRunsSelection } from './hooks/use-runs-selection';
import { exportRuns } from './lib/export';
import { RunsViewErrorBoundary } from './runs-view-error-boundary';
import type { GroupingOption, RunView } from './types';

function parseDateOrUndefined(dateStr: string | null | undefined): Date | undefined {
  if (!dateStr) return undefined;
  const d = new Date(dateStr);
  return Number.isNaN(d.getTime()) ? undefined : d;
}

export function toRunView(summary: RunSummary): RunView {
  return {
    id: summary.id,
    name: summary.name,
    status: summary.status,
    timezone: summary.timezone ?? undefined,
    startTime: parseDateOrUndefined(summary.run_start_ts_utc),
    endTime: parseDateOrUndefined(summary.run_end_ts_utc),
    createdAt: parseDateOrUndefined(summary.created_at),
    experimentId: summary.experiment_id ?? undefined,
  };
}

function getDensityFromStorage(): 'comfortable' | 'compact' {
  if (typeof window === 'undefined') return 'comfortable';
  try {
    const value = localStorage.getItem('runs_density');
    return value === 'comfortable' || value === 'compact' ? value : 'comfortable';
  } catch (e) {
    logError(e);
    return 'comfortable';
  }
}

function RunsViewContent() {
  const [runs, setRuns] = useState<RunView[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [groupBy, setGroupBy] = useState<GroupingOption>('none');

  const loadData = useCallback(async () => {
    try {
      setLoading(true);
      setError(null);
      const response = await runsAPI.list();
      setRuns(response.runs.map(toRunView));
    } catch (err) {
      logError(err);
      const message = err instanceof Error ? err.message : 'Failed to load runs';
      setError(message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const {
    filters,
    updateFilters,
    clearFilters,
    filteredRuns,
    hasActiveFilters,
    totalCount,
    filteredCount,
  } = useRunsFilters(runs);

  const router = useRouter();
  const { selectedRunIds, selectedRuns, updateSelection, clearSelection, selectionCount } =
    useRunsSelection(filteredRuns);

  const handleCompare = useCallback(() => {
    const params = new URLSearchParams();
    params.set('runs', [...selectedRunIds].join(','));
    router.push(`/analytics/compare?${params.toString()}`);
  }, [selectedRunIds, router]);

  const handleExport = async (format: 'csv' | 'json') => {
    const runsToExport = selectionCount > 0 ? selectedRuns : filteredRuns;
    try {
      await exportRuns(runsToExport, { format });
    } catch (err) {
      logError(err);
    }
  };

  const [density] = useState<'comfortable' | 'compact'>(getDensityFromStorage);

  if (loading) {
    return <RunsSkeleton />;
  }

  if (error) {
    return (
      <div className="flex flex-col items-center justify-center py-12 text-center">
        <p className="text-destructive mb-4">Error loading runs: {error}</p>
        <Button variant="outline" onClick={loadData}>
          Retry
        </Button>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <RunsFilters
        filters={filters}
        onFiltersChange={updateFilters}
        groupBy={groupBy}
        onGroupByChange={setGroupBy}
        totalCount={totalCount}
        filteredCount={filteredCount}
        onExport={() => handleExport('csv')}
        showExport={selectionCount === 0}
      />

      {selectionCount > 0 && (
        <SelectionToolbar
          selectedCount={selectionCount}
          onClearSelection={clearSelection}
          onExport={handleExport}
          onCompare={handleCompare}
        />
      )}

      {filteredRuns.length === 0 ? (
        <RunsEmptyState hasFilters={hasActiveFilters} onClearFilters={clearFilters} />
      ) : (
        <RunsTable
          runs={filteredRuns}
          loading={loading}
          onRowClick={() => {}}
          selectedRunIds={selectedRunIds}
          onSelectionChange={updateSelection}
          groupBy={groupBy}
          density={density}
        />
      )}
    </div>
  );
}

export default function RunsView() {
  return (
    <div className="px-4 lg:px-6 2xl:px-8 py-4">
      <RunsViewErrorBoundary>
        <Suspense fallback={<RunsSkeleton />}>
          <RunsViewContent />
        </Suspense>
      </RunsViewErrorBoundary>
    </div>
  );
}
