'use client';

import { useCallback, useMemo, useState } from 'react';
import type { RunView } from '../types';

export function useRunsSelection(runs: RunView[]) {
  const [selectedRunIds, setSelectedRunIds] = useState<Set<string>>(new Set());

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

  const selectAll = useCallback((runIds: string[]) => {
    setSelectedRunIds(new Set(runIds));
  }, []);

  const clearSelection = useCallback(() => {
    setSelectedRunIds(new Set());
  }, []);

  const updateSelection = useCallback((newSelection: Set<string>) => {
    setSelectedRunIds(newSelection);
  }, []);

  const isAllSelected = useMemo(() => {
    if (runs.length === 0) return false;
    return runs.every((run) => selectedRunIds.has(run.id));
  }, [runs, selectedRunIds]);

  const isIndeterminate = useMemo(() => {
    if (runs.length === 0) return false;
    const someSelected = runs.some((run) => selectedRunIds.has(run.id));
    return someSelected && !isAllSelected;
  }, [runs, selectedRunIds, isAllSelected]);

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
