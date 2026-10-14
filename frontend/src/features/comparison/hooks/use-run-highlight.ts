'use client';

import { useCallback, useState } from 'react';

export interface RunHighlight {
  /** The run every chart singles out: the previewed one, else the pinned one. */
  runId: string | null;
  pinnedRunId: string | null;
  preview: (runId: string | null) => void;
  togglePin: (runId: string) => void;
}

/**
 * Hovering or focusing a run chip previews its highlight; clicking pins it until clicked
 * again. A pin on a run that has left the cohort no longer applies.
 */
export function useRunHighlight(selectedRunIds: readonly string[]): RunHighlight {
  const [previewRunId, setPreviewRunId] = useState<string | null>(null);
  const [pinned, setPinned] = useState<string | null>(null);

  const togglePin = useCallback((runId: string) => {
    setPinned((current) => (current === runId ? null : runId));
  }, []);

  const pinnedRunId = pinned !== null && selectedRunIds.includes(pinned) ? pinned : null;
  const previewed =
    previewRunId !== null && selectedRunIds.includes(previewRunId) ? previewRunId : null;

  return {
    runId: previewed ?? pinnedRunId,
    pinnedRunId,
    preview: setPreviewRunId,
    togglePin,
  };
}
