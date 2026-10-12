'use client';

import { useCallback, useMemo, useState } from 'react';
import type { RunView } from '../types';

export function useRunsSelection(runs: RunView[]) {
  const [selectedRunIds, setSelectedRunIds] = useState<Set<string>>(new Set());
  const [selectedRunLookup, setSelectedRunLookup] = useState<Map<string, RunView>>(new Map());

  const clearSelection = useCallback(() => {
    setSelectedRunIds(new Set());
    setSelectedRunLookup(new Map());
  }, []);

  const updatePageSelection = useCallback(
    (newPageSelection: Set<string>) => {
      const pageIds = new Set(runs.map((run) => run.id));
      // Kept in pick order, not row order: Compare lists and colours the runs in this order.
      setSelectedRunIds((previous) => {
        const next = new Set(
          [...previous].filter((id) => !pageIds.has(id) || newPageSelection.has(id))
        );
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

  // `updatePageSelection` cannot express this: it is told the selection for the current
  // page and preserves every off-page id. Rebuilt from the existing lookup, not `runs`, so
  // off-page rows keep their names.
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
    clearSelection,
    retainSelection,
    updateSelection: updatePageSelection,
    selectionCount: selectedRunIds.size,
  };
}
