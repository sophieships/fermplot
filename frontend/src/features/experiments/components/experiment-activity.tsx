'use client';

import { humanizeCode } from '@/lib/status';
import { useQuery } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import Link from 'next/link';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { useCurrentUser } from '@/providers/auth-provider';
import { designFieldLabels } from '../lib/design-utils';
import { formatTimestamp } from '@/lib/format-timestamp';

const operationLabels: Record<string, string> = {
  'experiment.create': 'Created experiment',
  'experiment.update': 'Updated experiment',
  'experiment.factors.edit': 'Edited factors',
  'experiment.units.edit': 'Edited planned units',
  'experiment.conditions.edit': 'Edited conditions',
  'experiment.runs.bind': 'Assigned runs',
  'experiment.runs.unassign': 'Unassigned run',
  'experiment.runs.move': 'Moved runs',
  'experiment.start': 'Started experiment',
  'experiment.complete': 'Completed experiment',
  'experiment.reopen': 'Reopened experiment',
  'experiment.archive': 'Archived experiment',
  'experiment.restore': 'Restored experiment',
  'experiment.classify_legacy': 'Classified experiment',
  'experiment.references.add': 'Added reference run',
  'experiment.references.remove': 'Removed reference run',
  'experiment.duplicate': 'Created planned follow-up',
};
const fieldLabels: Record<string, string> = {
  ...designFieldLabels,
  factors: 'Factor definitions',
  units: 'Planned units',
  assignments: 'Condition assignments',
  bindings: 'Run assignments',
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
      ? humanizeCode(value)
      : value;
  return typeof value === 'number' || typeof value === 'boolean' ? String(value) : 'Value recorded';
}
function asRecord(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}
function DesignChange({
  field,
  before,
  after,
}: {
  field: string;
  before: unknown;
  after: unknown;
}) {
  const [visible, setVisible] = useState(20);
  const previous = asRecord(before),
    recorded = asRecord(after);
  const keys = Array.from(new Set([...Object.keys(previous), ...Object.keys(recorded)]));
  return (
    <div>
      <dt className="font-medium">
        {fieldLabels[field]} · {keys.length} changed
      </dt>
      <dd className="mt-2 space-y-3">
        {keys.slice(0, visible).map((key) => {
          const oldRow = asRecord(previous[key]),
            row = asRecord(recorded[key]);
          const fields = Array.from(new Set([...Object.keys(oldRow), ...Object.keys(row)]));
          const name = row.name ?? oldRow.name ?? row.label ?? oldRow.label;
          return (
            <div key={key} className="rounded border p-3">
              <p className="font-medium">
                {typeof name === 'string'
                  ? name
                  : field === 'assignments'
                    ? `${String(row.kind ?? oldRow.kind ?? 'Condition')} condition`
                    : `Unit at position ${String(row.position ?? oldRow.position ?? 'not retained')}`}
              </p>
              <dl className="mt-1 space-y-1">
                {fields
                  .filter((item) => !item.endsWith('_id') && item !== 'id')
                  .map((item) => (
                    <div key={item}>
                      <dt className="inline text-muted-foreground">
                        {fieldLabels[item] ?? humanizeCode(item)}:{' '}
                      </dt>
                      <dd className="inline break-words">
                        {Array.isArray(oldRow[item])
                          ? oldRow[item].join(', ')
                          : readableValue(item, oldRow[item])}{' '}
                        →{' '}
                        {Array.isArray(row[item])
                          ? row[item].join(', ')
                          : readableValue(item, row[item])}
                      </dd>
                    </div>
                  ))}
              </dl>
              <details className="mt-2 text-xs">
                <summary className="cursor-pointer">Retained identity evidence</summary>
                <p className="break-all">{key}</p>
                {fields
                  .filter((item) => item.endsWith('_id'))
                  .map((item) => (
                    <p key={item} className="break-all">
                      {humanizeCode(item)}: {readableValue(item, oldRow[item])} →{' '}
                      {readableValue(item, row[item])}
                    </p>
                  ))}
              </details>
            </div>
          );
        })}
        {visible < keys.length && (
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => setVisible((value) => value + 20)}
          >
            Show next 20 recorded changes
          </Button>
        )}
      </dd>
    </div>
  );
}
function BindingHistory({ before, after }: { before: unknown; after: unknown }) {
  const [visible, setVisible] = useState(20);
  const oldRows = asRecord(before),
    newRows = asRecord(after);
  const ids = Array.from(new Set([...Object.keys(oldRows), ...Object.keys(newRows)]));
  return (
    <div>
      <dt className="font-medium">Run assignments · {ids.length} changed</dt>
      <dd className="mt-2 space-y-3">
        {ids.slice(0, visible).map((id) => {
          const previous = asRecord(oldRows[id]),
            current = asRecord(newRows[id]);
          return (
            <div key={id} className="space-y-1 rounded border p-3">
              <Link
                className="text-primary underline underline-offset-4"
                prefetch={false}
                href={`/runs/${id}`}
              >
                Run {id.slice(0, 8)}
              </Link>
              <p>
                Previous:{' '}
                {typeof previous.unit_id === 'string'
                  ? `Unit ${previous.unit_id.slice(0, 8)}`
                  : previous.experiment_id
                    ? 'Experiment member without a planned unit'
                    : 'Unassigned'}
              </p>
              <p>
                Recorded:{' '}
                {typeof current.unit_id === 'string'
                  ? `Unit ${current.unit_id.slice(0, 8)}`
                  : current.experiment_id
                    ? 'Experiment member without a planned unit'
                    : 'Unassigned'}
              </p>
              <details className="text-xs">
                <summary className="cursor-pointer">Retained assignment evidence</summary>
                <p className="break-all">Run ID: {id}</p>
                {['experiment_id', 'unit_id', 'binding_id'].map((field) => (
                  <p key={field} className="break-all">
                    {humanizeCode(field)}: {readableValue(field, previous[field])} →{' '}
                    {readableValue(field, current[field])}
                  </p>
                ))}
              </details>
            </div>
          );
        })}
        {visible < ids.length && (
          <Button size="sm" variant="outline" onClick={() => setVisible((value) => value + 20)}>
            Show next 20 assignments
          </Button>
        )}
      </dd>
    </div>
  );
}
function FieldChange({ field, before, after }: { field: string; before: unknown; after: unknown }) {
  if (field === 'bindings') return <BindingHistory before={before} after={after} />;
  if (['factors', 'units', 'assignments'].includes(field))
    return <DesignChange field={field} before={before} after={after} />;
  const label = fieldLabels[field] ?? 'Experiment metadata';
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
                      <span className="flex flex-wrap items-center gap-2">
                        <span>
                          {change.actor} ·{' '}
                          {operationLabels[change.operation] ?? 'Recorded an experiment change'}
                        </span>
                        {change.delegated_credential_name !== null && (
                          <Badge variant="outline">
                            Agent credential: {change.delegated_credential_name}
                          </Badge>
                        )}
                      </span>
                      <time
                        className="text-muted-foreground font-mono text-xs"
                        dateTime={change.created_at}
                      >
                        {formatTimestamp(change.created_at)}
                      </time>
                    </div>
                    {change.reason && <p>{change.reason}</p>}
                    <p className="text-muted-foreground text-xs">
                      {change.changed_fields
                        .map((field) => fieldLabels[field] ?? 'Experiment metadata')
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
