import { lazy, Suspense, useState } from 'react';
import { LoadError } from '@/components/load-error';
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
import { useRunEvents } from '@/features/runs/hooks/use-run-events';
import { useRunFactCatalog } from '@/hooks/use-run-fact-catalog';
import type { ClassifiedRunEvent } from '@/lib/api/endpoints/runs';
import { eventSourceLabel } from '@/lib/event-source';
import { formatTimestamp, timestampTitle } from '@/lib/format-timestamp';
import type { DataRevision } from '@/lib/validation/common.schema';
import { RunFactDialog } from './run-fact-dialog';

const EventImportDialog = lazy(() => import('./event-import-dialog'));

export function EventsTab({
  runId,
  dataRevision,
  canEdit = false,
}: {
  runId: string;
  dataRevision: DataRevision;
  canEdit?: boolean;
}) {
  const events = useRunEvents(runId, { dataRevision });
  const kinds = useRunFactCatalog('eventKinds', Boolean(events.data?.length));
  const [importing, setImporting] = useState(false);
  const [editing, setEditing] = useState<ClassifiedRunEvent | null>(null);

  const loadError = events.error && (
    <LoadError error={events.error} onRetry={() => void events.refetch()} />
  );
  if (events.isPending) return <Skeleton className="h-48 w-full" />;
  if (!events.data) return loadError;
  return (
    <>
      {loadError}
      {canEdit && (
        <div className="mb-3 flex justify-end">
          <Button size="sm" onClick={() => setImporting(true)}>
            Import events
          </Button>
          {importing && (
            <Suspense fallback={<Skeleton className="h-8 w-24" />}>
              <EventImportDialog key={runId} runId={runId} onClose={() => setImporting(false)} />
            </Suspense>
          )}
        </div>
      )}
      {kinds.error && <LoadError error={kinds.error} onRetry={() => void kinds.refetch()} />}
      {events.data.length === 0 ? (
        <div className="flex items-center justify-center py-16 text-muted-foreground">
          No events recorded for this run.
        </div>
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Source label</TableHead>
              <TableHead>Kind</TableHead>
              <TableHead>Timestamp</TableHead>
              <TableHead>Source</TableHead>
              <TableHead>Description</TableHead>
              <TableHead>Created by</TableHead>
              {canEdit && (
                <TableHead>
                  <span className="sr-only">Actions</span>
                </TableHead>
              )}
            </TableRow>
          </TableHeader>
          <TableBody>
            {events.data.map((event) => (
              <TableRow key={event.id}>
                <TableCell className="font-medium">{event.event_type}</TableCell>
                <TableCell>
                  {kinds.data?.find((row) => row.code === event.event_kind)?.label ??
                    event.event_kind}
                </TableCell>
                <TableCell title={timestampTitle(event.event_ts_utc)}>
                  {event.source?.hours != null
                    ? `${event.source.hours} h`
                    : formatTimestamp(event.event_ts_utc)}
                </TableCell>
                <TableCell>{event.source ? eventSourceLabel(event.source) : '--'}</TableCell>
                <TableCell>{event.description ?? '--'}</TableCell>
                <TableCell>{event.created_by ?? '--'}</TableCell>
                {canEdit && (
                  <TableCell>
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={!kinds.data}
                      onClick={() => setEditing(event)}
                    >
                      Edit kind
                    </Button>
                  </TableCell>
                )}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      {editing && kinds.data && (
        <RunFactDialog
          event={editing}
          code={editing.event_kind}
          runId={runId}
          dataRevision={dataRevision}
          onClose={() => setEditing(null)}
        />
      )}
    </>
  );
}
