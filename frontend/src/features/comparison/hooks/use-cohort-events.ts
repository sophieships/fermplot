'use client';

import { useEffect, useRef, useState } from 'react';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { logError } from '@/lib/error-utils';
import type { RunEventSummary } from '@/lib/validation/runs.schema';

/**
 * The cohort's run events, for the bands every panel draws.
 *
 * `POST /runs/compare` returns measurements and no events, so they are fetched per run —
 * at most twelve small reads, and only when the cohort changes. Failure-quiet on purpose,
 * exactly like the run page's own marker fetch: the bands annotate the time axis, so a
 * failed read costs the grid its orange and nothing else.
 */
export function useCohortEvents(
  runIds: readonly string[]
): ReadonlyMap<string, readonly RunEventSummary[]> {
  const [events, setEvents] = useState<ReadonlyMap<string, readonly RunEventSummary[]>>(new Map());
  const controllerRef = useRef<AbortController | null>(null);
  // Keyed off the joined ids so a selection array rebuilt on every render fetches nothing.
  const key = runIds.join(',');

  useEffect(() => {
    controllerRef.current?.abort();
    const ids = key === '' ? [] : key.split(',');
    if (ids.length === 0) {
      setEvents(new Map());
      return;
    }
    const controller = new AbortController();
    controllerRef.current = controller;

    void (async () => {
      const results = await Promise.allSettled(
        ids.map((runId) => runsAPI.getEvents(runId, { signal: controller.signal }))
      );
      if (controller.signal.aborted) return;
      const next = new Map<string, readonly RunEventSummary[]>();
      results.forEach((result, index) => {
        if (result.status === 'fulfilled') next.set(ids[index], result.value.events);
        else logError(result.reason, { runId: ids[index], operation: 'fetchCohortEvents' });
      });
      setEvents(next);
    })();

    return () => controller.abort();
  }, [key]);

  return events;
}
