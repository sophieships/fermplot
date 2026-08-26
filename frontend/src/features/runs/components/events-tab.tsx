'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { formatRunTimestamp, runTimestampTitle } from '@/features/runs/lib/run-utils';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { logError } from '@/lib/error-utils';
import type { RunEventsResponse } from '@/lib/validation/runs.schema';

export function EventsTab({ runId }: { runId: string }) {
  const [events, setEvents] = useState<RunEventsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const requestControllerRef = useRef<AbortController | null>(null);

  const load = useCallback(async () => {
    requestControllerRef.current?.abort();
    const controller = new AbortController();
    requestControllerRef.current = controller;
    try {
      setLoading(true);
      setError(null);
      const response = await runsAPI.getEvents(runId, {
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      setEvents(response);
    } catch (err) {
      if (controller.signal.aborted) return;
      logError(err, { runId, operation: 'fetchEvents' });
      setError(err instanceof Error ? err.message : 'Failed to load events');
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }, [runId]);

  useEffect(() => {
    load();
    return () => requestControllerRef.current?.abort();
  }, [load]);

  if (loading) return <Skeleton className="h-48 w-full" />;
  if (error) {
    return (
      <div className="flex flex-col items-center justify-center py-8 text-center">
        <p className="text-destructive mb-4">{error}</p>
        <Button variant="outline" onClick={load}>
          Retry
        </Button>
      </div>
    );
  }
  if (!events || events.events.length === 0) {
    return (
      <div className="flex items-center justify-center py-16 text-muted-foreground">
        No events recorded for this run.
      </div>
    );
  }

  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Type</TableHead>
          <TableHead>Timestamp</TableHead>
          <TableHead>Description</TableHead>
          <TableHead>Created By</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {events.events.map((event) => (
          <TableRow key={event.id}>
            <TableCell className="font-medium">{event.event_type}</TableCell>
            <TableCell title={runTimestampTitle(event.event_ts_utc)}>
              {formatRunTimestamp(event.event_ts_utc)}
            </TableCell>
            <TableCell>{event.description ?? '--'}</TableCell>
            <TableCell>{event.created_by ?? '--'}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
