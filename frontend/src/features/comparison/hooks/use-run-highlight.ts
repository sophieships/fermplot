'use client';

import { useCallback, useEffect, useState } from 'react';

export interface RunHighlight {
  /** The run every chart singles out: the hovered one, else the focused one, else the pinned one. */
  runId: string | null;
  pinnedRunId: string | null;
  hover: (runId: string | null) => void;
  focus: (runId: string | null) => void;
  togglePin: (runId: string) => void;
}

/**
 * Hovering or focusing a run chip previews its highlight; clicking pins it until clicked
 * again. Hover and focus are kept apart so the pointer leaving a chip does not cancel the
 * highlight of the chip that still has keyboard focus. A run that leaves the cohort loses
 * its pin, so adding it back does not bring the old pin with it.
 */
export function useRunHighlight(selectedRunIds: readonly string[]): RunHighlight {
  const [hovered, setHovered] = useState<string | null>(null);
  const [focused, setFocused] = useState<string | null>(null);
  const [pinned, setPinned] = useState<string | null>(null);

  useEffect(() => {
    const drop = (current: string | null) =>
      current !== null && !selectedRunIds.includes(current) ? null : current;
    setHovered(drop);
    setFocused(drop);
    setPinned(drop);
  }, [selectedRunIds]);

  const togglePin = useCallback((runId: string) => {
    setPinned((current) => (current === runId ? null : runId));
  }, []);

  const member = (runId: string | null) =>
    runId !== null && selectedRunIds.includes(runId) ? runId : null;
  const pinnedRunId = member(pinned);

  return {
    runId: member(hovered) ?? member(focused) ?? pinnedRunId,
    pinnedRunId,
    hover: setHovered,
    focus: setFocused,
    togglePin,
  };
}
