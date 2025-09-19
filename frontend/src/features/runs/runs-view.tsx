"use client";

import { useState, useEffect, Suspense } from 'react';
import { Button } from '@/components/ui/button';
import { IconDownload, IconPlus, IconChartBar } from '@tabler/icons-react';
import { RunsFilters } from './components/runs-filters';
import { RunsTable } from './components/runs-table';
import { RunsSkeleton } from './components/runs-skeleton';
import { RunsEmptyState } from './components/runs-empty-state';
import { useRunsFilters } from './hooks/use-runs-filters';
import { useRunsSelection } from './hooks/use-runs-selection';
import { getMockRunsData } from './lib/mock-data';
import { Run, GroupingOption } from './types';
import { exportRuns } from './lib/export';

function RunsViewContent() {
  const [runs, setRuns] = useState<Run[]>([]);
  const [loading, setLoading] = useState(true);
  const [groupBy, setGroupBy] = useState<GroupingOption>('experiment');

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

  if (loading) {
    return <RunsSkeleton />;
  }

  return (
    <div className="space-y-6">
      {/* Page header */}
      <div className="flex flex-col sm:flex-row justify-between items-start sm:items-center gap-4">
        <div>
          <h1 className="text-2xl font-bold">Bioprocess Runs</h1>
          <p className="text-gray-600 dark:text-gray-400 mt-1">
            Monitor and analyze your bioprocess experiments
          </p>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" onClick={() => handleExport('csv')}>
            <IconDownload className="h-4 w-4 mr-2" />
            Export
          </Button>
          <Button>
            <IconPlus className="h-4 w-4 mr-2" />
            New Run
          </Button>
        </div>
      </div>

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
      />

      {/* Selection toolbar (shows when items are selected) */}
      {selectionCount > 0 && (
        <div className="flex items-center justify-between bg-blue-50 dark:bg-blue-950 p-3 rounded-lg">
          <span className="text-sm font-medium">
            {selectionCount} run{selectionCount !== 1 ? 's' : ''} selected
          </span>
          <div className="flex gap-2">
            <Button size="sm" variant="outline" onClick={() => handleExport('csv')}>
              Export Selected
            </Button>
            <Button size="sm" variant="outline">
              <IconChartBar className="h-4 w-4 mr-1" />
              Compare
            </Button>
            <Button size="sm" variant="ghost" onClick={clearSelection}>
              Clear Selection
            </Button>
          </div>
        </div>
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
          selectedRunIds={selectedRunIds}
          onSelectionChange={updateSelection}
          groupBy={groupBy}
          onRowClick={(run) => console.log('Row clicked:', run)}
        />
      )}
    </div>
  );
}

export default function RunsView() {
  return (
    <div className="container mx-auto px-4 py-8">
      <Suspense fallback={<RunsSkeleton />}>
        <RunsViewContent />
      </Suspense>
    </div>
  );
} 