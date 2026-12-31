import { useQuery } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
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
import { referenceSetsAPI } from '@/lib/api/endpoints/reference-sets';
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

function NewSet({
  runId,
  runs,
  onSave,
}: {
  runId: string;
  runs: readonly TargetRun[];
  onSave: (id: string) => void;
}) {
  const { scopeKey } = useCurrentUser();
  const [name, setName] = useState('');
  const [selected, setSelected] = useState(() =>
    runs.filter((run) => run.id !== runId && runs.length <= 12)
  );
  const library = useRunLibrary({ status: [RunStatus.RUNNING, RunStatus.COMPLETED] });
  const command = useReceiptCommand({
    invalidate: [listKey(scopeKey)],
    refusal: (failure) => {
      if (!isAPIError(failure) || failure.status >= 500) return null;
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
    const receipt = await command.run(commandSignature('reference_set.create', body), (key) =>
      referenceSetsAPI.create(body, key)
    );
    if (receipt) onSave(receipt.result.id);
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
        <Button disabled={!name.trim() || !selected.length} onClick={() => void save()}>
          Save set ({selected.length}/11)
        </Button>
      </div>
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
                    disabled={!checked && selected.length >= 11}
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
  const [revision, setRevision] = useState(0);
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
  const band = useQuery({
    ...fresh,
    refetchOnWindowFocus: false,
    queryKey: ['reference-band', scopeKey, setId, runId, anchor, occurrence, revision],
    enabled: Boolean(selected && !selected.archived && !selected.run_ids.includes(runId)),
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
  useEffect(() => {
    if (!selected || selected.archived) return;
    const refresh = () => setRevision((current) => current + 1);
    window.addEventListener('focus', refresh);
    const channel =
      typeof BroadcastChannel === 'undefined'
        ? null
        : new BroadcastChannel(RUN_DATA_REVISION_CHANNEL);
    if (channel)
      channel.onmessage = (event) => {
        const update = parseRunDataRevisionMessage(event.data);
        if (
          update?.scopeKey === scopeKey &&
          (update.runId === runId || selected.run_ids.includes(update.runId))
        )
          refresh();
      };
    return () => {
      channel?.close();
      window.removeEventListener('focus', refresh);
    };
  }, [selected, runId, scopeKey]);
  const canSave = permitsWorkspaceWrite(principal?.active_workspace?.role, 'scientist');
  return (
    <>
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        <Select
          value={runId}
          onValueChange={(id) => {
            setRunId(id);
            setSetId('');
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
        <Select value={setId} onValueChange={setSetId}>
          <SelectTrigger aria-label="Reference set" className="max-w-full">
            <SelectValue placeholder="Choose reference set" />
          </SelectTrigger>
          <SelectContent>
            {canSave && <SelectItem value="new">New reference set</SelectItem>}
            {sets.data?.map((set) => (
              <SelectItem
                key={set.id}
                value={set.id}
                disabled={set.archived || set.run_ids.includes(runId)}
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
        {selected && (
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
            <Button size="sm" variant="outline" onClick={() => void refetch()}>
              Refresh
            </Button>
          </>
        )}
      </div>
      {sets.error ? (
        <LoadError error={getApiErrorMessage(sets.error)} onRetry={() => void sets.refetch()} />
      ) : sets.isPending ? (
        'Loading sets…'
      ) : setId === 'new' || (canSave && sets.data?.length === 0) ? (
        <NewSet key={runId} runs={runs} runId={runId} onSave={setSetId} />
      ) : !sets.data?.length ? (
        'No reference sets in this workspace.'
      ) : selected?.archived ? (
        'A reference run was archived. Choose another set.'
      ) : (
        selected &&
        (band.isPaused ? (
          'Reconnect to check the latest readings.'
        ) : band.isFetching || sets.isFetching ? (
          'Comparing runs…'
        ) : band.error ? (
          <LoadError error={getApiErrorMessage(band.error)} onRetry={() => void refetch()} />
        ) : (
          band.data && <ReferenceChart key={band.dataUpdatedAt} data={band.data} runId={runId} />
        ))
      )}
      {kinds.error && (
        <LoadError error={getApiErrorMessage(kinds.error)} onRetry={() => void kinds.refetch()} />
      )}
    </>
  );
}
