'use client';

import { useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import type { SourceKind } from '@/lib/validation/experiment-responses.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import {
  type BindingKind,
  INPUT_PAGE_SIZE,
  runAsReference,
  runLabel,
  useResponseInputInstances,
  useResponseInputRuns,
} from '../hooks/use-run-instances';
import { designSelectClass } from '../lib/design-utils';
import type { BindingDraft } from '../lib/response-window-drafts';

export function InputPages({
  offset,
  total,
  size = INPUT_PAGE_SIZE,
  label,
  disabled,
  onChange,
}: {
  offset: number;
  total: number;
  size?: number;
  label: string;
  disabled: boolean;
  onChange: (offset: number) => void;
}) {
  if (total <= size && offset === 0) return null;
  return (
    <nav aria-label={`${label} pages`} className="mt-2 flex flex-wrap items-center gap-2">
      <Button
        type="button"
        size="sm"
        variant="outline"
        disabled={disabled || offset === 0}
        onClick={() => onChange(Math.max(0, offset - size))}
      >
        Previous {label}
      </Button>
      <span className="text-muted-foreground text-xs">
        {offset + 1}–{Math.min(offset + size, total)} of {total}
      </span>
      <Button
        type="button"
        size="sm"
        variant="outline"
        disabled={disabled || offset + size >= total}
        onClick={() => onChange(offset + size)}
      >
        Next {label}
      </Button>
    </nav>
  );
}
function acquisitionSourceKind(source: SourceKind) {
  if (source === 'measurements') return 'timeseries';
  if (source === 'assay_results') return 'assay';
  return undefined;
}

function SavedBinding({
  experimentId,
  kind,
  sourceKind,
  binding,
  disabled,
  remove,
}: {
  experimentId: string;
  kind: BindingKind;
  sourceKind: SourceKind;
  binding: BindingDraft;
  disabled: boolean;
  remove?: () => void;
}) {
  const runs = useResponseInputRuns(experimentId, {
    ids: [binding.run_id],
    include_references: true,
    include_archived: true,
  });
  const run = !runs.error && !runs.isFetching ? runs.data?.runs[0] : undefined;
  const source = kind === 'acquisition' ? acquisitionSourceKind(sourceKind) : undefined;
  const unknownSource = kind === 'acquisition' && source === undefined;
  const instances = useResponseInputInstances(
    experimentId,
    run,
    kind,
    { ids: [binding.instance_id], source_kind: source },
    !unknownSource
  );
  const instance =
    !instances.error && !instances.isFetching && run ? instances.data?.choices[0] : undefined;
  const failed = Boolean(runs.error || instances.error);
  return (
    <li className="flex flex-wrap items-center gap-2 py-2">
      <span className="min-w-0 flex-1 break-words text-sm">
        {run ? runLabel(run) : `${failed ? 'Run unavailable' : 'Loading run'} · ${binding.run_id}`}
        <span className="text-muted-foreground block text-xs">
          {instance?.label ??
            `${unknownSource ? 'Unknown acquisition source' : failed || (run && runAsReference(run) === undefined) ? `${kind} unavailable` : `Loading ${kind}`} · ${binding.instance_id}`}
        </span>
        {kind === 'event' && (
          <span className="text-muted-foreground block text-xs">
            {binding.event_kind ? `Expected kind: ${binding.event_kind}` : 'No kind recorded'}
          </span>
        )}
        {failed && (
          <span className="text-muted-foreground block text-xs">
            The saved binding is retained.
            {remove ? ' Remove it explicitly to change the definition.' : ''}
          </span>
        )}
      </span>
      {failed && (
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() => {
            void runs.refetch();
            if (run && runAsReference(run) !== undefined && !unknownSource)
              void instances.refetch();
          }}
        >
          Retry binding labels
        </Button>
      )}
      {remove && (
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={disabled}
          aria-label={`Remove ${kind} binding for ${run?.name ?? binding.run_id}`}
          onClick={remove}
        >
          Remove
        </Button>
      )}
    </li>
  );
}
function BindingChooser({
  experimentId,
  kind,
  sourceKind,
  bindings,
  disabled,
  onChange,
}: BindingProps) {
  const [offset, setOffset] = useState(0);
  const [search, setSearch] = useState('');
  const [references, setReferences] = useState(false);
  const [archived, setArchived] = useState(false);
  const [runId, setRunId] = useState('');
  const [instanceId, setInstanceId] = useState('');
  const [instanceOffset, setInstanceOffset] = useState(0);
  const [instanceSearch, setInstanceSearch] = useState('');
  const runs = useResponseInputRuns(
    experimentId,
    {
      limit: INPUT_PAGE_SIZE,
      offset,
      search: search.trim() || undefined,
      include_references: references,
      include_archived: archived,
    },
    !disabled
  );
  const page = !runs.error && !runs.isFetching && !disabled ? runs.data : undefined;
  const run = page?.runs.find((row) => row.id === runId);
  const source = kind === 'acquisition' ? acquisitionSourceKind(sourceKind) : undefined;
  const unknownSource = kind === 'acquisition' && source === undefined;
  const canLoadChoices = runAsReference(run) !== undefined && !unknownSource;
  const choices = useResponseInputInstances(
    experimentId,
    run,
    kind,
    {
      limit: INPUT_PAGE_SIZE,
      offset: instanceOffset,
      ...(kind === 'acquisition'
        ? {
            source_kind: source,
            search: instanceSearch.trim() || undefined,
          }
        : kind === 'event'
          ? { event_type: instanceSearch.trim() || undefined }
          : { phase_type: instanceSearch.trim() || undefined }),
    },
    !disabled && canLoadChoices
  );
  const current =
    page &&
    run &&
    canLoadChoices &&
    !choices.error &&
    !choices.isFetching &&
    choices.data?.context.study.record_revision === page.study.record_revision &&
    choices.data.context.study.context_revision === page.study.context_revision &&
    choices.data.context.run.data_revision === run.data_revision
      ? choices.data
      : undefined;
  const selected = current?.choices.find((row) => row.id === instanceId);
  const resetInstance = () => {
    setInstanceId('');
    setInstanceOffset(0);
    setInstanceSearch('');
  };
  const resetRun = () => {
    setRunId('');
    resetInstance();
  };
  const refresh = () => {
    resetRun();
    void runs.refetch();
  };
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-4 text-sm">
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={references}
            disabled={disabled}
            onChange={(event) => {
              setReferences(event.target.checked);
              setOffset(0);
              resetRun();
            }}
          />
          Include current reference runs
        </label>
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={archived}
            disabled={disabled}
            onChange={(event) => {
              setArchived(event.target.checked);
              setOffset(0);
              resetRun();
            }}
          />
          Include archived runs
        </label>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-2">
          <label className="block text-sm">
            Search runs
            <Input
              value={search}
              maxLength={120}
              disabled={disabled}
              onChange={(event) => {
                setSearch(event.target.value);
                setOffset(0);
                resetRun();
              }}
            />
          </label>
          <label className="block text-sm">
            Run
            <select
              className={designSelectClass}
              value={run?.id ?? ''}
              disabled={disabled || !page}
              onChange={(event) => {
                setRunId(event.target.value);
                resetInstance();
              }}
            >
              <option value="">
                {runs.error
                  ? 'Runs unavailable'
                  : !page
                    ? 'Loading runs…'
                    : page.runs.length
                      ? 'Choose a run'
                      : 'No matching runs'}
              </option>
              {page?.runs.map((row) => (
                <option
                  key={row.id}
                  value={row.id}
                  disabled={bindings.some((binding) => binding.run_id === row.id)}
                >
                  {runLabel(row)}
                  {bindings.some((binding) => binding.run_id === row.id) ? ' · Bound' : ''}
                </option>
              ))}
            </select>
          </label>
          {Boolean(runs.error) && <LoadError error={runs.error} onRetry={refresh} />}
          <InputPages
            label="runs"
            offset={offset}
            total={page?.total ?? 0}
            disabled={disabled || !page}
            onChange={(value) => {
              setOffset(value);
              resetRun();
            }}
          />
        </div>
        <div className="space-y-2">
          <label className="block text-sm">
            {kind === 'acquisition' ? 'Search acquisition labels' : `Filter exact ${kind} type`}
            <Input
              value={instanceSearch}
              maxLength={kind === 'acquisition' ? 120 : 50}
              disabled={disabled || !canLoadChoices}
              onChange={(event) => {
                setInstanceSearch(event.target.value);
                setInstanceOffset(0);
                setInstanceId('');
              }}
            />
          </label>
          <label className="block text-sm">
            {`${kind[0].toUpperCase()}${kind.slice(1)} in that run`}
            <select
              className={designSelectClass}
              value={selected?.id ?? ''}
              disabled={disabled || !current}
              onChange={(event) => setInstanceId(event.target.value)}
            >
              <option value="">
                {!run
                  ? 'Choose a run first'
                  : !canLoadChoices
                    ? 'Choices unavailable for this run'
                    : choices.error
                      ? 'Choices unavailable'
                      : !current
                        ? 'Loading current choices…'
                        : current.choices.length
                          ? `Choose a ${kind}`
                          : `No matching ${kind}s`}
              </option>
              {current?.choices.map((row) => (
                <option key={row.id} value={row.id}>
                  {row.label}
                </option>
              ))}
            </select>
          </label>
          {Boolean(choices.error) && run && (
            <LoadError
              error={choices.error}
              onRetry={() => {
                setInstanceId('');
                void choices.refetch();
              }}
            />
          )}
          {run && choices.data && !choices.error && !choices.isFetching && !current && (
            <p role="status" className="text-sm">
              The run or experiment changed.{' '}
              <Button type="button" size="sm" variant="outline" onClick={refresh}>
                Refresh runs
              </Button>
            </p>
          )}
          <InputPages
            label={`${kind}s`}
            offset={instanceOffset}
            total={current?.total ?? 0}
            disabled={disabled || !current}
            onChange={(value) => {
              setInstanceOffset(value);
              setInstanceId('');
            }}
          />
        </div>
      </div>
      <Button
        type="button"
        size="sm"
        variant="outline"
        disabled={disabled || !run || !selected || bindings.some((row) => row.run_id === run.id)}
        onClick={() => {
          if (!run || !selected || bindings.some((row) => row.run_id === run.id)) return;
          onChange([
            ...bindings,
            {
              run_id: run.id,
              instance_id: selected.id,
              ...('event_kind' in selected && typeof selected.event_kind === 'string'
                ? { event_kind: selected.event_kind }
                : {}),
            },
          ]);
          resetRun();
        }}
      >
        Bind run to {kind}
      </Button>
    </div>
  );
}
type BindingProps = {
  experimentId: string;
  kind: BindingKind;
  sourceKind: SourceKind;
  bindings: BindingDraft[];
  disabled: boolean;
  onChange: (bindings: BindingDraft[]) => void;
};
export function ResponseSavedBindings(
  props: Omit<BindingProps, 'onChange'> & { onChange?: BindingProps['onChange'] }
) {
  const { scopeKey } = useCurrentUser();
  const [offset, setOffset] = useState(0);
  const savedOffset = Math.min(offset, Math.max(0, Math.ceil(props.bindings.length / 10) - 1) * 10);
  return (
    <div className="space-y-3">
      {props.bindings.length ? (
        <>
          <ul className="divide-y">
            {props.bindings.slice(savedOffset, savedOffset + 10).map((binding) => (
              <SavedBinding
                key={`${scopeKey}:${props.experimentId}:${binding.run_id}:${binding.instance_id}`}
                {...props}
                binding={binding}
                remove={
                  props.onChange
                    ? () =>
                        props.onChange?.(
                          props.bindings.filter((row) => row.run_id !== binding.run_id)
                        )
                    : undefined
                }
              />
            ))}
          </ul>
          <InputPages
            label="saved bindings"
            offset={savedOffset}
            total={props.bindings.length}
            size={10}
            disabled={props.disabled}
            onChange={setOffset}
          />
        </>
      ) : (
        <p className="text-muted-foreground text-sm">No runs bound yet.</p>
      )}
    </div>
  );
}
export function ResponseBindingsEditor(props: BindingProps) {
  const { scopeKey } = useCurrentUser();
  return (
    <div className="space-y-3 rounded-md border p-3" data-testid={`bindings-${props.kind}`}>
      <ResponseSavedBindings {...props} />
      <BindingChooser
        key={`${scopeKey}:${props.experimentId}:${props.kind}:${props.sourceKind}`}
        {...props}
      />
    </div>
  );
}
