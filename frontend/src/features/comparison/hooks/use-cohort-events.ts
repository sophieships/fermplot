'use client';

import { useEffect, useRef, useState } from 'react';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { logError } from '@/lib/error-utils';
import type { RunEventSummary } from '@/lib/validation/runs.schema';

// Fetched per run: `POST /runs/compare` returns no events. Failure-quiet: the bands only annotate the axis.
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
