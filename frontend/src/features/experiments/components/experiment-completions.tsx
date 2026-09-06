'use client';

import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { experimentActionsAPI } from '@/lib/api/endpoints/experiment-actions';
import type { CompletionSnapshotDetail } from '@/lib/validation/experiment-actions.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { formatRunTimestamp } from '@/features/runs/lib/run-utils';
import { isExperimentAccessError } from '../lib/experiment-utils';
import { CompletionResponseEvidence } from './completion-evidence';
import { ExperimentDesignExport } from './experiment-design-export';
import { DesignPageNav, DesignUnavailable } from './design-controls';

function evidenceText(value: unknown): string {
  if (value === null || value === undefined) return '—';
  return typeof value === 'object' ? JSON.stringify(value) : String(value);
}
function RetainedTable({
  label,
  rows,
  columns,
}: {
  label: string;
  rows: Record<string, unknown>[];
  columns: { key: string; label: string }[];
}) {
  const [offset, setOffset] = useState(0);
  return (
    <details className="rounded-md border p-3">
      <summary className="cursor-pointer text-sm font-medium">
        {label} · {rows.length}
      </summary>
      {rows.length ? (
        <>
          <div className="mt-3 max-w-full overflow-x-auto">
            <table className="w-full text-left text-xs">
              <caption className="sr-only">{label} retained at completion</caption>
              <thead>
                <tr>
                  {columns.map((column) => (
                    <th key={column.key} className="border-b p-2 font-medium">
                      {column.label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.slice(offset, offset + 20).map((row, index) => (
                  <tr key={String(row.id ?? offset + index)}>
                    {columns.map((column) => (
                      <td key={column.key} className="max-w-72 break-words border-b p-2 align-top">
                        {evidenceText(row[column.key])}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <DesignPageNav
            offset={offset}
            total={rows.length}
            disabled={false}
            label={`${label} evidence pages`}
            onChange={setOffset}
          />
        </>
      ) : (
        <p className="text-muted-foreground mt-2 text-sm">None retained.</p>
      )}
    </details>
  );
}
export function CompletionEvidence({
  snapshot,
  pinsLoading,
  onPinOffsetChange,
  onDenied,
}: {
  snapshot: CompletionSnapshotDetail;
  pinsLoading: boolean;
  onPinOffsetChange: (offset: number) => void;
  onDenied: () => void;
}) {
  const versions = new Map(snapshot.context.factor_versions.map((row) => [row.id, row]));
  const units = new Map(snapshot.context.design_units.map((row) => [row.id, row]));
  const catalogue = new Map(snapshot.context.catalogue_units.map((row) => [row.id, row]));
  const conditions = snapshot.context.conditions.map((row) => {
    const version = versions.get(row.factor_version_id);
    return {
      ...row,
      unit_label: units.get(row.unit_id)?.label ?? row.unit_id,
      factor_name: version?.name,
      factor_version: version?.version,
      unit_symbol:
        version?.dimensionless === true
          ? 'dimensionless'
          : version?.unit_id
            ? catalogue.get(version.unit_id)?.symbol
            : undefined,
    };
  });
  return (
    <div className="min-w-0 space-y-4">
      <ExperimentDesignExport experimentId={snapshot.experiment_id} snapshot={snapshot} />
      <div>
        <h3 className="text-sm font-medium">Retained conclusion</h3>
        <p className="mt-2 whitespace-pre-wrap break-words text-sm">{snapshot.conclusion}</p>
      </div>
      <p className="text-muted-foreground text-xs">
        Completed by {snapshot.actor} · {formatRunTimestamp(snapshot.created_at)} · study revision{' '}
        {snapshot.record_revision} · context revision {snapshot.context_revision}
      </p>
      <CompletionResponseEvidence
        snapshot={snapshot}
        pinsLoading={pinsLoading}
        onPinOffsetChange={onPinOffsetChange}
        onDenied={onDenied}
      />
      {snapshot.reason && (
        <div>
          <h3 className="text-sm font-medium">Reason</h3>
          <p className="mt-1 whitespace-pre-wrap break-words text-sm">{snapshot.reason}</p>
        </div>
      )}
      <div className="space-y-2">
        <h3 className="text-sm font-medium">
          Design retained as {evidenceText(snapshot.context.experiment.name)}
        </h3>
        <p className="text-muted-foreground text-xs">
          Names, values and identities below come from this completion milestone.
        </p>
        <RetainedTable
          label="Planned units"
          rows={snapshot.context.design_units}
          columns={[
            { key: 'label', label: 'Unit' },
            { key: 'sample_role', label: 'Sample role' },
            { key: 'block_label', label: 'Block' },
            { key: 'replicate_group', label: 'Replicate group' },
            { key: 'current_run_id', label: 'Execution ID' },
          ]}
        />
        <RetainedTable
          label="Conditions"
          rows={conditions}
          columns={[
            { key: 'unit_label', label: 'Unit' },
            { key: 'kind', label: 'Kind' },
            { key: 'factor_name', label: 'Pinned factor' },
            { key: 'factor_version', label: 'Version' },
            { key: 'value_numeric', label: 'Numeric value' },
            { key: 'value_categorical', label: 'Category' },
            { key: 'unit_symbol', label: 'Unit' },
            { key: 'provenance', label: 'Provenance' },
            { key: 'reason', label: 'Reason' },
          ]}
        />
        <RetainedTable
          label="Executions"
          rows={snapshot.context.runs}
          columns={[
            { key: 'name', label: 'Run' },
            { key: 'id', label: 'ID' },
            { key: 'experiment_id', label: 'Home experiment ID' },
            { key: 'data_revision', label: 'Data revision' },
            { key: 'status', label: 'Status at completion' },
          ]}
        />
      </div>
      <details className="rounded-md border p-3 text-xs">
        <summary className="cursor-pointer font-medium">Milestone identity and digest</summary>
        <dl className="mt-2 space-y-2">
          {[
            ['Snapshot', snapshot.id],
            ['Receipt', snapshot.receipt_id],
            ['Change', snapshot.change_id],
            ['Digest', snapshot.digest],
          ].map(([label, value]) => (
            <div key={label}>
              <dt className="text-muted-foreground">{label}</dt>
              <dd className="break-all font-mono">{value}</dd>
            </div>
          ))}
        </dl>
      </details>
    </div>
  );
}
function SnapshotDialog({
  experimentId,
  snapshotId,
  onClose,
}: {
  experimentId: string;
  snapshotId: string;
  onClose: () => void;
}) {
  const { scopeKey } = useCurrentUser();
  const [pinOffset, setPinOffset] = useState(0);
  const query = useQuery({
    queryKey: ['experiment', scopeKey, experimentId, 'completion-snapshot', snapshotId, pinOffset],
    queryFn: ({ signal }) =>
      experimentActionsAPI.snapshot(experimentId, snapshotId, pinOffset, { signal }),
    // The frozen matrix stays up while the next pin page loads; only the pins change.
    placeholderData: (previousData, previousQuery) =>
      previousQuery?.state.error ? undefined : previousData,
    retry: false,
  });
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>Completion milestone</DialogTitle>
          <DialogDescription>
            Immutable evidence retained when this study was completed.
          </DialogDescription>
        </DialogHeader>
        {isExperimentAccessError(query.error) ? (
          <DesignUnavailable />
        ) : query.error ? (
          <div role="alert" className="space-y-2 text-sm">
            <p>Could not load this milestone.</p>
            <Button variant="outline" onClick={() => void query.refetch()}>
              Retry milestone
            </Button>
          </div>
        ) : query.data ? (
          <CompletionEvidence
            snapshot={query.data}
            pinsLoading={query.isFetching}
            onPinOffsetChange={setPinOffset}
            onDenied={onClose}
          />
        ) : (
          <p role="status" className="text-sm">
            Loading completion evidence…
          </p>
        )}
      </DialogContent>
    </Dialog>
  );
}
function CompletionSession({ experimentId }: { experimentId: string }) {
  const { scopeKey } = useCurrentUser();
  const [offset, setOffset] = useState(0),
    [selected, setSelected] = useState<string | null>(null);
  const query = useQuery({
    queryKey: ['experiment', scopeKey, experimentId, 'completion-snapshots', offset],
    queryFn: ({ signal }) => experimentActionsAPI.snapshots(experimentId, offset, { signal }),
    retry: false,
  });
  if (isExperimentAccessError(query.error)) return <DesignUnavailable />;
  return (
    <section aria-label="Completion milestones" className="space-y-3 border-t pt-5">
      <h2 className="text-sm font-medium">Completion milestones</h2>
      {query.error ? (
        <div role="alert" className="text-sm">
          Could not load milestones.{' '}
          <Button size="sm" variant="outline" onClick={() => void query.refetch()}>
            Retry milestones
          </Button>
        </div>
      ) : query.isPending ? (
        <p role="status" className="text-muted-foreground text-sm">
          Loading milestones…
        </p>
      ) : (
        <>
          {query.data.snapshots.length ? (
            <ul className="divide-y rounded-md border">
              {query.data.snapshots.map((snapshot) => (
                <li
                  key={snapshot.id}
                  className="flex flex-wrap items-start justify-between gap-3 p-3"
                >
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-medium">{formatRunTimestamp(snapshot.created_at)}</p>
                    <p className="text-muted-foreground text-xs">
                      {snapshot.actor} · revision {snapshot.record_revision}
                    </p>
                    <p className="mt-2 line-clamp-3 whitespace-pre-wrap break-words text-sm">
                      {snapshot.conclusion}
                    </p>
                  </div>
                  <Button variant="outline" size="sm" onClick={() => setSelected(snapshot.id)}>
                    View retained evidence
                  </Button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-muted-foreground text-sm">
              No completion milestones have been recorded.
            </p>
          )}
          <DesignPageNav
            offset={offset}
            total={query.data.total}
            disabled={query.isFetching}
            label="Completion milestone pages"
            onChange={setOffset}
          />
        </>
      )}
      {selected && (
        <SnapshotDialog
          key={selected}
          experimentId={experimentId}
          snapshotId={selected}
          onClose={() => setSelected(null)}
        />
      )}
    </section>
  );
}
export function ExperimentCompletions({ experimentId }: { experimentId: string }) {
  const { scopeKey, isSwitching } = useCurrentUser();
  if (isSwitching) return null;
  return <CompletionSession key={`${scopeKey}:${experimentId}`} experimentId={experimentId} />;
}
