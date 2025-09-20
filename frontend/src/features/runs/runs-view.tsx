"use client";

import { useState, useEffect, Suspense } from 'react';
import { Button } from '@/components/ui/button';
import { IconDownload, IconPlus } from '@tabler/icons-react';
import { RunsFilters } from './components/runs-filters';
import { RunsTable } from './components/runs-table';
import { RunsSkeleton } from './components/runs-skeleton';
import { RunsEmptyState } from './components/runs-empty-state';
import { SelectionToolbar } from './components/selection-toolbar';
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