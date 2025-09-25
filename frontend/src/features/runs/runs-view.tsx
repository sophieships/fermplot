"use client";

import { Suspense, useEffect, useState } from 'react';
import { RunsEmptyState } from './components/runs-empty-state';
import { RunsFilters } from './components/runs-filters';
import { RunsSkeleton } from './components/runs-skeleton';
import { RunsTable } from './components/runs-table';
import { SelectionToolbar } from './components/selection-toolbar';
import { useRunsFilters } from './hooks/use-runs-filters';
import { useRunsSelection } from './hooks/use-runs-selection';
import { exportRuns } from './lib/export';
import { getMockRunsData } from './lib/mock-data';
import { GroupingOption, Run } from './types';

function RunsViewContent() {
  const [runs, setRuns] = useState<Run[]>([]);
  const [loading, setLoading] = useState(true);
  const [groupBy, setGroupBy] = useState<GroupingOption>('none');

  // Load mock data
  useEffect(() => {
    async function loadData() {
      try {
        setLoading(true);
        const data = await getMockRunsData();
        setRuns(data.runs);
      } catch (error) {
        console.error('Failed to load runs:', error);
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
    filteredCount
  } = useRunsFilters(runs);

  const {
    selectedRunIds,
    selectedRuns,
    updateSelection,
    clearSelection,
    selectionCount
  } = useRunsSelection(filteredRuns);

  // Handle export
  const handleExport = async (format: 'csv' | 'json') => {
    const runsToExport = selectionCount > 0 ? selectedRuns : filteredRuns;
    await exportRuns(runsToExport, {
      format,
      includeMetadata: true,
      includeMeasurements: true
    });
  };

  // Density preference (persist to localStorage)
  const [density] = useState<'comfortable' | 'compact'>(() => {
    if (typeof window === 'undefined') return 'comfortable';
    return (localStorage.getItem('runs_density') as 'comfortable' | 'compact') || 'comfortable';
  });

  if (loading) {
    return <RunsSkeleton />;
  }

  return (
    <div className="space-y-6">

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
        <RunsEmptyState
          hasFilters={hasActiveFilters}
          onClearFilters={clearFilters}
        />
      ) : (
        <RunsTable
          runs={filteredRuns}
          loading={loading}
          onRowClick={(run) => console.log('Row clicked:', run)}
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
    <div className="mx-auto px-3 sm:px-4 lg:px-5 2xl:max-w-none 2xl:px-2 py-4">
      <Suspense fallback={<RunsSkeleton />}>
        <RunsViewContent />
      </Suspense>
    </div>
  );
} 