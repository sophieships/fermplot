'use client';

import { useQuery } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { useCurrentUser } from '@/providers/auth-provider';
import { formatRunTimestamp } from '@/features/runs/lib/run-utils';

const fieldLabels: Record<string, string> = {
  name: 'Name',
  objective: 'Objective',
  description: 'Description',
  experiment_type: 'Experiment type',
  program: 'Program',
  owner_membership_id: 'Owner',
  predecessor_id: 'Predecessor',
  status: 'Status',
};
function readableValue(field: string, value: unknown): string {
  if (value === null || value === undefined || value === '') return 'Not set';
  if (typeof value === 'string')
    return field === 'experiment_type' || field === 'status'
      ? value.replaceAll('_', ' ').replace(/^./, (first) => first.toUpperCase())
      : value;
  return typeof value === 'number' || typeof value === 'boolean' ? String(value) : 'Value recorded';
}
function FieldChange({ field, before, after }: { field: string; before: unknown; after: unknown }) {
  const label = fieldLabels[field] ?? 'Study metadata';
  const reference = field === 'owner_membership_id' || field === 'predecessor_id';
  return (
    <div className="break-words [overflow-wrap:anywhere]">
      <dt className="font-medium">{label}</dt>
      <dd className="text-muted-foreground whitespace-pre-wrap">
        {reference ? (
          <>
            <span>
              {after == null
                ? `${label} cleared`
                : before == null
                  ? `${label} assigned`
                  : `${label} changed`}
            </span>
            <details className="mt-1 text-xs">
              <summary className="cursor-pointer">Reference evidence</summary>
              <p>Previous: {typeof before === 'string' ? before : 'Not assigned'}</p>
              <p>Recorded: {typeof after === 'string' ? after : 'Not assigned'}</p>
              <p>Names are not stored in this change record.</p>
            </details>
          </>
        ) : (
          <>
            <span>{readableValue(field, before)}</span>
            <span aria-hidden="true"> → </span>
            <span className="sr-only"> changed to </span>
            <span>{readableValue(field, after)}</span>
          </>
        )}
      </dd>
    </div>
  );
}

export function ExperimentActivity({ experimentId }: { experimentId: string }) {
  const { scopeKey } = useCurrentUser();
  const [offset, setOffset] = useState(0);
  const query = useQuery({
    queryKey: ['experiment', scopeKey, experimentId, 'activity', offset],
    queryFn: ({ signal }) => experimentsAPI.activity(experimentId, offset, { signal }),
    retry: false,
  });
  useEffect(() => {
    if (query.data && offset >= query.data.total && offset)
      setOffset(Math.max(0, Math.ceil(query.data.total / 20) - 1) * 20);
  }, [query.data, offset]);
  return (
    <section aria-labelledby="experiment-activity-heading" className="space-y-3">
      <h2 id="experiment-activity-heading" className="text-sm font-medium">
        Activity
      </h2>
      {query.isPending && (
        <p role="status" className="text-muted-foreground text-sm">
          Loading activity…
        </p>
      )}
      {query.error ? (
        <div role="alert" className="text-sm">
          Could not load activity.{' '}
          <Button variant="outline" size="sm" onClick={() => void query.refetch()}>
            Retry
          </Button>
        </div>
      ) : (
        query.data && (
          <>
            {!query.data.changes.length && (
              <p className="text-muted-foreground text-sm">No authored changes recorded.</p>
            )}
            {query.data.changes.length > 0 && (
              <ol className="divide-y rounded-md border bg-card">
                {query.data.changes.map((change) => (
                  <li key={change.id} className="space-y-2 p-4 text-sm">
                    <div className="flex flex-wrap justify-between gap-2">
                      <span>
                        {change.actor} ·{' '}
                        {change.operation === 'experiment.create'
                          ? 'Created experiment'
                          : change.operation === 'experiment.update'
                            ? 'Updated experiment'
                            : 'Recorded a study change'}
                      </span>
                      <time
                        className="text-muted-foreground font-mono text-xs"
                        dateTime={change.created_at}
                      >
                        {formatRunTimestamp(change.created_at)}
                      </time>
                    </div>
                    {change.reason && <p>{change.reason}</p>}
                    <p className="text-muted-foreground text-xs">
                      {change.changed_fields
                        .map((field) => fieldLabels[field] ?? 'Study metadata')
                        .join(', ')}
                    </p>
                    <details>
                      <summary className="text-primary cursor-pointer">
                        View recorded changes
                      </summary>
                      <dl className="mt-2 space-y-2">
                        {change.changed_fields.map((field) => (
                          <FieldChange
                            key={field}
                            field={field}
                            before={change.before?.[field]}
                            after={change.after[field]}
                          />
                        ))}
                      </dl>
                      <details className="mt-3 text-xs">
                        <summary className="cursor-pointer">Revision evidence</summary>
                        <p>
                          Record revision {change.record_revision} · Context revision{' '}
                          {change.context_revision}
                        </p>
                      </details>
                    </details>
                  </li>
                ))}
              </ol>
            )}
            {query.data.total > 20 && (
              <nav aria-label="Activity pages" className="flex items-center gap-3">
                <Button
                  variant="outline"
                  size="sm"
                  disabled={!offset}
                  onClick={() => setOffset(offset - 20)}
                >
                  Previous
                </Button>
                <span className="text-xs">
                  Page {offset / 20 + 1} of {Math.ceil(query.data.total / 20)}
                </span>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={offset + 20 >= query.data.total}
                  onClick={() => setOffset(offset + 20)}
                >
                  Next
                </Button>
              </nav>
            )}
          </>
        )
      )}
    </section>
  );
}
