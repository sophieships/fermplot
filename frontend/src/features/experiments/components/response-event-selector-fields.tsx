'use client';

import { LoadError } from '@/components/load-error';
import { Label } from '@/components/ui/label';
import { useRunFactCatalog } from '@/features/runs';
import type { SourceKind } from '@/lib/validation/experiment-responses.schema';
import { designSelectClass } from '../lib/design-utils';
import type { EventSelectorDraft } from '../lib/response-window-drafts';
import { ResponseBindingsEditor } from './response-bindings-editor';

export function ResponseEventSelectorFields({
  id,
  label,
  experimentId,
  sourceKind,
  draft,
  disabled,
  onChange,
}: {
  id: string;
  label: string;
  experimentId: string;
  sourceKind: SourceKind;
  draft: EventSelectorDraft;
  disabled: boolean;
  onChange: (selector: EventSelectorDraft) => void;
}) {
  const choosingKind = draft.policy === 'unique_event_kind:v1';
  const kinds = useRunFactCatalog('eventKinds', choosingKind);
  return (
    <div className="space-y-3">
      <div>
        <Label htmlFor={`${id}-policy`}>{label} per run</Label>
        <select
          id={`${id}-policy`}
          className={designSelectClass}
          value={draft.policy}
          disabled={disabled}
          onChange={(event) =>
            onChange({
              ...draft,
              policy:
                event.target.value === 'explicit_per_run:v1'
                  ? 'explicit_per_run:v1'
                  : 'unique_event_kind:v1',
            })
          }
        >
          {draft.policy === 'unique_event_type:v1' && (
            <option value="unique_event_type:v1" disabled>
              Source label: {draft.legacyType}
            </option>
          )}
          <option value="unique_event_kind:v1">The single event of a kind</option>
          <option value="explicit_per_run:v1">Bound explicitly per run</option>
        </select>
      </div>
      {choosingKind && (
        <div>
          <Label htmlFor={`${id}-kind`}>{label} kind</Label>
          <select
            id={`${id}-kind`}
            className={designSelectClass}
            value={draft.kind}
            disabled={disabled || !kinds.data}
            onChange={(event) => onChange({ ...draft, kind: event.target.value })}
          >
            <option value="">{kinds.isPending ? 'Loading…' : 'Choose a kind'}</option>
            {draft.kind && !kinds.data?.some((row) => row.code === draft.kind) && (
              <option value={draft.kind}>{draft.kind}</option>
            )}
            {kinds.data?.map((row) => (
              <option key={row.code} value={row.code}>
                {row.label}
                {row.retired_at ? ' (retired)' : ''}
              </option>
            ))}
          </select>
          {kinds.isError && <LoadError error={kinds.error} onRetry={() => void kinds.refetch()} />}
        </div>
      )}
      {draft.policy === 'explicit_per_run:v1' && (
        <fieldset>
          <legend className="text-sm font-medium">{label} bindings</legend>
          <ResponseBindingsEditor
            experimentId={experimentId}
            kind="event"
            sourceKind={sourceKind}
            bindings={draft.bindings}
            disabled={disabled}
            onChange={(bindings) => onChange({ ...draft, bindings })}
          />
        </fieldset>
      )}
    </div>
  );
}
