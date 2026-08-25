'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { logError } from '@/lib/error-utils';
import type { RunEventSummary } from '@/lib/validation/runs.schema';

/**
 * A run's events, for the chart that draws them as markers (#565).
 *
 * Read-only and failure-quiet on purpose: the markers are an annotation of the
 * time axis, so a failed fetch costs the chart its verticals and nothing else --
 * the events tab is where a reader is told the list could not be loaded, with
 * its own error state and retry.
 *
 * `enabled` keeps the request with the surface that needs it: the run page holds
 * seven tabs and only the data tab draws markers.
 */
export function useRunEvents(
  runId: string,
  { enabled = true }: { enabled?: boolean } = {}
): readonly RunEventSummary[] | undefined {
  const [events, setEvents] = useState<readonly RunEventSummary[] | undefined>(undefined);
  const controllerRef = useRef<AbortController | null>(null);

  const load = useCallback(async () => {
    controllerRef.current?.abort();
    if (!enabled) return;
    const controller = new AbortController();
    controllerRef.current = controller;
    try {
      const response = await runsAPI.getEvents(runId, { signal: controller.signal });
      if (controller.signal.aborted) return;
      setEvents(response.events);
    } catch (error) {
      if (controller.signal.aborted) return;
      logError(error, { runId, operation: 'fetchRunEventMarkers' });
      setEvents(undefined);
    }
  }, [runId, enabled]);

  useEffect(() => {
    // A run's events belong to that run: keeping the previous set while the new
    // one loads would draw one run's markers on another's curves.
    setEvents(undefined);
    void load();
    return () => controllerRef.current?.abort();
  }, [load]);

  return events;
}
