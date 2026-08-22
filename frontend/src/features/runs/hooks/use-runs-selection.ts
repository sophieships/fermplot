'use client';

import { useCallback, useMemo, useState } from 'react';
import type { RunView } from '../types';

export function useRunsSelection(runs: RunView[]) {
  const [selectedRunIds, setSelectedRunIds] = useState<Set<string>>(new Set());
  const [selectedRunLookup, setSelectedRunLookup] = useState<Map<string, RunView>>(new Map());

  const toggleRunSelection = useCallback(
    (runId: string) => {
      setSelectedRunIds((prev) => {
        const newSet = new Set(prev);
        if (newSet.has(runId)) {
          newSet.delete(runId);
          setSelectedRunLookup((lookup) => {
            const next = new Map(lookup);
            next.delete(runId);
            return next;
          });
        } else {
          newSet.add(runId);
          const run = runs.find((candidate) => candidate.id === runId);
          if (run) {
            setSelectedRunLookup((lookup) => new Map(lookup).set(runId, run));
          }
        }
        return newSet;
      });
    },
    [runs]
  );

  const selectAll = useCallback(
    (runIds: string[]) => {
      setSelectedRunIds(new Set(runIds));
      setSelectedRunLookup(
        new Map(runs.filter((run) => runIds.includes(run.id)).map((run) => [run.id, run]))
      );
    },
    [runs]
  );

  const clearSelection = useCallback(() => {
    setSelectedRunIds(new Set());
    setSelectedRunLookup(new Map());
  }, []);

  const updatePageSelection = useCallback(
    (newPageSelection: Set<string>) => {
      const pageIds = new Set(runs.map((run) => run.id));
      setSelectedRunIds((previous) => {
        const next = new Set([...previous].filter((id) => !pageIds.has(id)));
        for (const id of newPageSelection) {
          if (pageIds.has(id)) next.add(id);
        }
        return next;
      });
      setSelectedRunLookup((previous) => {
        const next = new Map(previous);
        for (const id of pageIds) {
          if (!newPageSelection.has(id)) next.delete(id);
        }
        for (const run of runs) {
          if (newPageSelection.has(run.id)) next.set(run.id, run);
        }
        return next;
      });
    },
    [runs]
  );

  /**
   * Keep only `keepIds`, wherever they live.
   *
   * `updatePageSelection` cannot express this: it is told the selection *for the current
   * page*, so it preserves every previously-selected id that is off-page and discards any
   * argument id that is. Narrowing a cross-page selection through it would keep rows that
   * should have gone and drop ones that should have stayed. The lookup is rebuilt from the
   * existing lookup rather than from `runs`, so off-page rows keep their names.
   */
  const retainSelection = useCallback((keepIds: ReadonlySet<string>) => {
    setSelectedRunIds((previous) => new Set([...previous].filter((id) => keepIds.has(id))));
    setSelectedRunLookup((previous) => {
      const next = new Map<string, RunView>();
      for (const [id, run] of previous) {
        if (keepIds.has(id)) next.set(id, run);
      }
      return next;
    });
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

  const selectedRuns = useMemo(
    () =>
      [...selectedRunIds]
        .map((id) => selectedRunLookup.get(id))
        .filter((run): run is RunView => run !== undefined),
    [selectedRunIds, selectedRunLookup]
  );

  return {
    selectedRunIds,
    selectedRuns,
    toggleRunSelection,
    selectAll,
    clearSelection,
    retainSelection,
    updateSelection: updatePageSelection,
    isAllSelected,
    isIndeterminate,
    selectionCount: selectedRunIds.size,
  };
}
