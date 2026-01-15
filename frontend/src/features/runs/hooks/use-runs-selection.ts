'use client';

import { useCallback, useMemo, useState } from 'react';
import type { Run } from '../types';

export function useRunsSelection(runs: Run[]) {
  const [selectedRunIds, setSelectedRunIds] = useState<Set<string>>(new Set());

  // Toggle selection for a single run
  const toggleRunSelection = useCallback((runId: string) => {
    setSelectedRunIds((prev) => {
      const newSet = new Set(prev);
      if (newSet.has(runId)) {
        newSet.delete(runId);
      } else {
        newSet.add(runId);
      }
      return newSet;
    });
  }, []);

  // Select all visible runs
  const selectAll = useCallback((runIds: string[]) => {
    setSelectedRunIds(new Set(runIds));
  }, []);

  // Clear all selections
  const clearSelection = useCallback(() => {
    setSelectedRunIds(new Set());
  }, []);

  // Update selection (for AG-Grid integration)
  const updateSelection = useCallback((newSelection: Set<string>) => {
    setSelectedRunIds(newSelection);
  }, []);

  // Check if all visible runs are selected
  const isAllSelected = useMemo(() => {
    if (runs.length === 0) return false;
    return runs.every((run) => selectedRunIds.has(run.id));
  }, [runs, selectedRunIds]);

  // Check if some (but not all) visible runs are selected
  const isIndeterminate = useMemo(() => {
    if (runs.length === 0) return false;
    const someSelected = runs.some((run) => selectedRunIds.has(run.id));
    return someSelected && !isAllSelected;
  }, [runs, selectedRunIds, isAllSelected]);

  // Get selected run objects
  const selectedRuns = useMemo(() => {
    return runs.filter((run) => selectedRunIds.has(run.id));
  }, [runs, selectedRunIds]);

  return {
    selectedRunIds,
    selectedRuns,
    toggleRunSelection,
    selectAll,
    clearSelection,
    updateSelection,
    isAllSelected,
    isIndeterminate,
    selectionCount: selectedRunIds.size,
  };
}
