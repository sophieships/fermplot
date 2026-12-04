'use client';

import { LoadError } from '@/components/load-error';
import { Skeleton } from '@/components/ui/skeleton';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { useRunEvents } from '@/features/runs/hooks/use-run-events';
import { formatTimestamp, timestampTitle } from '@/lib/format-timestamp';
import type { DataRevision } from '@/lib/validation/common.schema';

export function EventsTab({ runId, dataRevision }: { runId: string; dataRevision: DataRevision }) {
  const events = useRunEvents(runId, { dataRevision });

  const loadError = events.error && (
    <LoadError error={events.error} onRetry={() => void events.refetch()} />
  );
  if (events.isPending) return <Skeleton className="h-48 w-full" />;
  if (!events.data) return loadError;
  if (events.data.length === 0) {
    return (
      <>
        {loadError}
        <div className="flex items-center justify-center py-16 text-muted-foreground">
          No events recorded for this run.
        </div>
      </>
    );
  }

  return (
    <>
      {loadError}
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Type</TableHead>
            <TableHead>Timestamp</TableHead>
            <TableHead>Description</TableHead>
            <TableHead>Created by</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {events.data.map((event) => (
            <TableRow key={event.id}>
              <TableCell className="font-medium">{event.event_type}</TableCell>
              <TableCell title={timestampTitle(event.event_ts_utc)}>
                {formatTimestamp(event.event_ts_utc)}
              </TableCell>
              <TableCell>{event.description ?? '--'}</TableCell>
              <TableCell>{event.created_by ?? '--'}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </>
  );
}
