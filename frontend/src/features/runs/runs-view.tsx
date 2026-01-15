'use client';

import { Suspense, useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { RunsEmptyState } from './components/runs-empty-state';
import { RunsFilters } from './components/runs-filters';
import { RunsSkeleton } from './components/runs-skeleton';
import { RunsTable } from './components/runs-table';
import { SelectionToolbar } from './components/selection-toolbar';
import { useRunsFilters } from './hooks/use-runs-filters';
import { useRunsSelection } from './hooks/use-runs-selection';
import { exportRuns } from './lib/export';
import { getMockRunsData } from './lib/mock-data';
import type { GroupingOption, Run } from './types';

function RunsViewContent() {
  const [runs, setRuns] = useState<Run[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [groupBy, setGroupBy] = useState<GroupingOption>('none');

  // Load mock data
  useEffect(() => {
    async function loadData() {
      try {
        setLoading(true);
        const data = await getMockRunsData();
        setRuns(data.runs);
      } catch (err) {
        const message = err instanceof Error ? err.message : 'Failed to load runs';
        setError(message);
      } finally {
        setLoading(false);
      }
    }
    loadData();
  }, []);

  // Filter and selection hooks
  const {
    filters,
    updateFilters,
    clearFilters,
    filteredRuns,
    hasActiveFilters,
    totalCount,
    filteredCount,
  } = useRunsFilters(runs);

  const { selectedRunIds, selectedRuns, updateSelection, clearSelection, selectionCount } =
    useRunsSelection(filteredRuns);

  // Handle export
  const handleExport = async (format: 'csv' | 'json') => {
    const runsToExport = selectionCount > 0 ? selectedRuns : filteredRuns;
    await exportRuns(runsToExport, {
      format,
      includeMetadata: true,
      includeMeasurements: true,
    });
  };

  // Density preference (persist to localStorage)
  const [density] = useState<'comfortable' | 'compact'>(() => {
    if (typeof window === 'undefined') {
      return 'comfortable';
    }

    try {
      return (localStorage.getItem('runs_density') as 'comfortable' | 'compact') ?? 'comfortable';
    } catch (error) {
      console.warn('Unable to read runs density preference:', error);
      return 'comfortable';
    }
  });

  if (loading) {
    return <RunsSkeleton />;
  }

  if (error) {
    return (
      <div className="flex flex-col items-center justify-center py-12 text-center">
        <p className="text-destructive mb-4">Error loading runs: {error}</p>
        <Button variant="outline" onClick={() => window.location.reload()}>
          Retry
        </Button>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {/* Summary cards (optional - can be added in future commit) */}
      {/* <RunsSummaryCards runs={filteredRuns} /> */}

      {/* Filters */}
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

      {/* Selection toolbar */}
      {selectionCount > 0 && (
        <SelectionToolbar
          selectedCount={selectionCount}
          onClearSelection={clearSelection}
          onExport={handleExport}
        />
      )}

      {/* Table or empty state */}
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
      <Suspense fallback={<RunsSkeleton />}>
        <RunsViewContent />
      </Suspense>
    </div>
  );
}
