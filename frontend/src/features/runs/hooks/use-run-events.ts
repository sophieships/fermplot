'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { logError } from '@/lib/error-utils';
import type { RunEventSummary } from '@/lib/validation/runs.schema';

export function useRunEvents(
  runId: string,
  { enabled = true, dataRevision }: { enabled?: boolean; dataRevision?: string } = {}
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
      logError(error, { runId, dataRevision, operation: 'fetchRunEventMarkers' });
      setEvents(undefined);
      toast.error('The run events could not be read, so the charts carry no markers.');
    }
  }, [runId, enabled, dataRevision]);

  useEffect(() => {
    // Keeping the previous set while the new one loads would draw one run's markers on another's curves.
    setEvents(undefined);
    void load();
    return () => controllerRef.current?.abort();
  }, [load]);

  return events;
}
