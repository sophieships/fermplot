import { useQuery } from '@tanstack/react-query';
import { useCallback, useEffect, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { TablePagination } from '@/components/table-pagination';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import { useRunFactCatalog } from '@/hooks/use-run-fact-catalog';
import { type ReferenceSet, referenceSetsAPI } from '@/lib/api/endpoints/reference-sets';
import { isAPIError } from '@/lib/api/errors';
import { problemCode } from '@/lib/api/problem';
import { getApiErrorMessage } from '@/lib/error-utils';
import {
  parseRunDataRevisionMessage,
  RUN_DATA_REVISION_CHANNEL,
} from '@/lib/run-data-revision-sync';
import { RunStatus } from '@/lib/run-status';
import { humanizeCode } from '@/lib/status';
import { EVENT_ORDINALS, type EventOccurrence } from '@/lib/validation/series.schema';
import { permitsWorkspaceWrite } from '@/lib/workspace-role';
import { useCurrentUser } from '@/providers/auth-provider';
import { RUN_LIBRARY_PAGE_SIZE, useRunLibrary } from '../hooks/use-run-library';
import { parseEventOccurrence } from '../lib/compare-alignment';
import { ReferenceChart } from './reference-chart';

export type TargetRun = { id: string; name: string };

const listKey = (scope: string) => ['reference-sets', scope] as const;
const fresh = { staleTime: 0, gcTime: 0, refetchOnWindowFocus: true, retry: false };

function SetEditor({
  existing,
  runId,
  runs,
  onSave,
}: {
  runId: string;
  runs: readonly TargetRun[];
  existing?: ReferenceSet;
  onSave: (id: string) => void;
}) {
  const { scopeKey } = useCurrentUser();
  const [original] = useState(existing);
  const [name, setName] = useState(original?.name ?? '');
  const [selected, setSelected] = useState(() =>
    original
      ? original.run_ids.map((id) => ({ id, name: original.names[id] }))
      : runs.filter((run) => run.id !== runId)
  );
  const archived = selected.filter((run) => existing?.archived_run_ids.includes(run.id));
  const library = useRunLibrary({ status: [RunStatus.RUNNING, RunStatus.COMPLETED] });
  const command = useReceiptCommand({
    invalidate: [listKey(scopeKey)],
    refusal: (failure) => {
      if (!isAPIError(failure) || failure.status >= 500) return null;
      if (failure.status === 412)
        return { error: 'The set changed. Cancel and reopen it to review the latest members.' };
      return {
        error:
          problemCode(failure.body) === 'reference_name_taken'
            ? 'That name is taken. Choose another.'
            : getApiErrorMessage(failure),
      };
    },
  });
  async function save() {
    const body = { name: name.trim(), run_ids: selected.map((run) => run.id) };
    const receipt = await command.run(
      commandSignature('reference_set.save', [original?.id, original?.record_revision, body]),
      (key) =>
        original ? referenceSetsAPI.edit(original, body, key) : referenceSetsAPI.create(body, key)
    );
    if (receipt) {
      if (typeof BroadcastChannel !== 'undefined') {
        const updates = new BroadcastChannel(RUN_DATA_REVISION_CHANNEL);
        updates.postMessage({ scopeKey, referenceSet: receipt.result.id });
        updates.close();
      }
      onSave(receipt.result.id);
    }
  }
  function remove(id: string) {
    setSelected(selected.filter((run) => run.id !== id));
  }
  return (
    <fieldset disabled={command.busy} className="min-w-0 space-y-3">
      <div className="flex flex-wrap gap-2">
        <Input
          className="flex-1"
          aria-label="Set name"
          placeholder="Set name"
          value={name}
          maxLength={120}
          onChange={(e) => setName(e.target.value)}
        />
        <Button
          disabled={!name.trim() || !selected.length || archived.length > 0}
          onClick={() => void save()}
        >
          Save set ({selected.length}/48)
        </Button>
      </div>
      {archived.length > 0 && (
        <div role="alert">
          Remove archived runs before saving · {archived.map((run) => run.name).join(', ')}
        </div>
      )}
      {command.error && <div role="alert">{command.error}</div>}
      <div className="flex flex-wrap gap-1">
        {selected.map((run) => (
          <Button
            key={run.id}
            size="xs"
            variant="secondary"
            aria-label={`Remove ${run.name}`}
            onClick={() => remove(run.id)}
          >
            {run.name} ×
          </Button>
        ))}
      </div>
      <Input
        aria-label="Find reference runs"
        placeholder="Find reference runs"
        value={library.search}
        onChange={(e) => library.setSearch(e.target.value)}
      />
      {library.error ? (
        <LoadError error={library.error} onRetry={library.reload} />
      ) : library.loading ? (
        'Loading runs…'
      ) : (
        <div className="max-h-64 overflow-auto divide-y">
          {library.runs
            .filter((r) => r.id !== runId)
            .map((run) => {
              const checked = selected.some((r) => r.id === run.id);
              return (
                <label className="flex items-center gap-2 py-2 text-sm" key={run.id}>
                  <Checkbox
                    checked={checked}
                    disabled={!checked && selected.length >= 48}
                    onCheckedChange={() =>
                      checked
                        ? remove(run.id)
                        : setSelected([...selected, { id: run.id, name: run.name }])
                    }
                  />
                  {run.name}
                  <span className="ml-auto text-xs text-muted-foreground">
                    {run.experiment_name}
                  </span>
                </label>
              );
            })}
          {!library.runs.some((run) => run.id !== runId) && 'No other runs found.'}
        </div>
      )}
      <TablePagination
        offset={library.offset}
        limit={RUN_LIBRARY_PAGE_SIZE}
        total={library.total}
        onOffsetChange={library.setOffset}
        label="Reference run pages"
      />
    </fieldset>
  );
}

export default function ReferenceView({ runs }: { runs: readonly TargetRun[] }) {
  const { scopeKey, principal } = useCurrentUser();
  const [runId, setRunId] = useState(runs[0].id);
  const [editing, setEditing] = useState(false);
  const [setId, setSetId] = useState('');
  const [anchor, setAnchor] = useState('elapsed');
  const [occurrence, setOccurrence] = useState<EventOccurrence>('first');
  const kinds = useRunFactCatalog('eventKinds');
  const sets = useQuery({
    ...fresh,
    queryKey: listKey(scopeKey),
    queryFn: ({ signal }) => referenceSetsAPI.list(signal),
  });
  const selected = sets.data?.find((set) => set.id === setId);
  const available = Boolean(selected && !selected.archived && !selected.run_ids.includes(runId));
  const band = useQuery({
    ...fresh,
    refetchOnWindowFocus: false,
    queryKey: [
      'reference-band',
      scopeKey,
      setId,
      runId,
      anchor,
      occurrence,
      selected?.record_revision,
    ],
    enabled: available && !editing,
    queryFn: ({ signal }) =>
      referenceSetsAPI.compare(
        setId,
        runId,
        anchor === 'elapsed' ? undefined : anchor,
        occurrence,
        signal
      ),
  });
  const { refetch } = band;
  const { refetch: reloadSets } = sets;
  const refresh = useCallback(() => {
    void reloadSets();
    if (available && !editing) void refetch();
  }, [available, editing, refetch, reloadSets]);
  useEffect(() => {
    window.addEventListener('focus', refresh);
    const channel =
      typeof BroadcastChannel === 'undefined'
        ? null
        : new BroadcastChannel(RUN_DATA_REVISION_CHANNEL);
    if (channel)
      channel.onmessage = (event) => {
        if (event.data?.scopeKey === scopeKey && event.data.referenceSet) refresh();
        const update = parseRunDataRevisionMessage(event.data);
        if (
          update?.scopeKey === scopeKey &&
          (update.runId === runId || selected?.run_ids.includes(update.runId))
        )
          refresh();
      };
    return () => {
      channel?.close();
      window.removeEventListener('focus', refresh);
    };
  }, [selected, runId, scopeKey, refresh]);
  const canSave = permitsWorkspaceWrite(principal?.active_workspace?.role, 'scientist');
  if (canSave && sets.data?.length === 0 && !setId) setSetId('new');
  return (
    <>
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        <Select
          value={runId}
          onValueChange={(id) => {
            setRunId(id);
            setSetId('');
            setEditing(false);
          }}
        >
          <SelectTrigger aria-label="Run to compare" className="max-w-full">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {runs.map((run) => (
              <SelectItem key={run.id} value={run.id}>
                {run.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Select
          value={setId}
          onValueChange={(id) => {
            setSetId(id);
            setEditing(false);
          }}
        >
          <SelectTrigger aria-label="Reference set" className="max-w-full">
            <SelectValue placeholder="Choose reference set" />
          </SelectTrigger>
          <SelectContent>
            {canSave && <SelectItem value="new">New reference set</SelectItem>}
            {sets.data?.map((set) => (
              <SelectItem
                key={set.id}
                value={set.id}
                disabled={!canSave && (set.archived || set.run_ids.includes(runId))}
              >
                {set.name}
                {set.archived
                  ? ' · archived run'
                  : set.run_ids.includes(runId)
                    ? ' · includes this run'
                    : ''}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {selected && canSave && (
          <Button variant="secondary" size="sm" onClick={() => setEditing(!editing)}>
            {editing ? 'Cancel' : 'Edit set'}
          </Button>
        )}
        {available && !editing && (
          <>
            <Select value={anchor} onValueChange={setAnchor}>
              <SelectTrigger aria-label="Alignment" className="max-w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="elapsed">Elapsed time</SelectItem>
                {kinds.data?.map((kind) => (
                  <SelectItem key={kind.code} value={kind.code}>
                    {kind.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            {anchor !== 'elapsed' && (
              <Select
                value={String(occurrence)}
                onValueChange={(v) => setOccurrence(parseEventOccurrence(v) ?? 'first')}
              >
                <SelectTrigger aria-label="Event occurrence">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {[...EVENT_ORDINALS, 'last'].map((v) => (
                    <SelectItem key={v} value={v}>
                      {humanizeCode(v)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            )}
          </>
        )}
        <Button size="sm" variant="outline" onClick={refresh}>
          Refresh
        </Button>
      </div>
      {(sets.isFetching || band.isFetching) && <div role="status">Checking for changes…</div>}
      {sets.error && (
        <LoadError error={getApiErrorMessage(sets.error)} onRetry={() => void sets.refetch()} />
      )}
      {!sets.data ? (
        sets.isPending && 'Loading sets…'
      ) : canSave && (editing || setId === 'new') ? (
        <SetEditor
          existing={selected}
          key={runId + setId}
          runs={runs}
          runId={runId}
          onSave={(id) => {
            setSetId(id);
            setEditing(false);
          }}
        />
      ) : !sets.data?.length ? (
        'No reference sets in this workspace.'
      ) : selected?.archived ? (
        'A reference run was archived. Remove it or choose another set.'
      ) : selected?.run_ids.includes(runId) ? (
        'Choose a set without this run.'
      ) : (
        selected &&
        (band.isPaused ? (
          'Reconnect to check the latest readings.'
        ) : band.isPending ? (
          'Comparing runs…'
        ) : band.error ? (
          <LoadError error={getApiErrorMessage(band.error)} onRetry={() => void refetch()} />
        ) : (
          band.data &&
          (band.data.record_revision !== selected.record_revision ? (
            'Set membership changed. Refresh to compare again.'
          ) : (
            <ReferenceChart
              key={JSON.stringify([
                setId,
                runId,
                anchor,
                occurrence,
                band.data.record_revision,
                band.data.input_revisions,
              ])}
              data={band.data}
              runId={runId}
            />
          ))
        ))
      )}
      {kinds.error && (
        <LoadError error={getApiErrorMessage(kinds.error)} onRetry={() => void kinds.refetch()} />
      )}
    </>
  );
}
