'use client';

import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import type { DesignCatalogUnit } from '@/lib/api/endpoints/experiment-design';
import { humanizeCode } from '@/lib/status';
import { textareaClass } from '@/lib/textarea-class';
import type { ConditionKind } from '@/lib/validation/experiment-design.schema';
import type { ConditionDraft } from '../lib/design-drafts';
import { designSelectClass, factorUnitLabel, hasKnownFactorKind } from '../lib/design-utils';
import { ConditionEvidence } from './condition-evidence';

export function ConditionDraftEditor({
  draft,
  kind,
  units,
  update,
}: {
  draft: ConditionDraft;
  kind: ConditionKind;
  units: readonly DesignCatalogUnit[];
  update: (
    id: string,
    field: 'value' | 'provenance' | 'reason' | 'useCurrentDefinition',
    value: string | boolean
  ) => void;
}) {
  if (!hasKnownFactorKind(draft.factor)) {
    return <p className="text-muted-foreground text-sm">Unknown factor type</p>;
  }
  return (
    <fieldset className="space-y-3 rounded-md border bg-card p-4">
      <legend className="px-1 text-sm font-medium">{draft.factor.name}</legend>
      {draft.original && (
        <ConditionEvidence assignment={draft.original} factor={draft.factor} units={units} />
      )}
      <div className="space-y-1">
        <Label htmlFor={`condition-value-${draft.factor.id}`}>
          {humanizeCode(kind)} value · {factorUnitLabel(draft.factor.active_version, units)}
        </Label>
        {draft.factor.kind === 'numeric' ? (
          <Input
            id={`condition-value-${draft.factor.id}`}
            inputMode="decimal"
            value={draft.value}
            maxLength={80}
            onChange={(event) => update(draft.factor.id, 'value', event.target.value)}
            className="font-mono"
            placeholder="Missing"
          />
        ) : (
          <select
            id={`condition-value-${draft.factor.id}`}
            value={draft.value}
            className={designSelectClass}
            onChange={(event) => update(draft.factor.id, 'value', event.target.value)}
          >
            <option value="">Missing / clear existing value</option>
            {draft.original?.value_categorical &&
              !draft.factor.active_version.levels?.includes(draft.original.value_categorical) && (
                <option value={draft.original.value_categorical}>
                  {draft.original.value_categorical} (earlier definition)
                </option>
              )}
            {draft.factor.active_version.levels?.map((level) => (
              <option value={level} key={level}>
                {level}
              </option>
            ))}
          </select>
        )}
        <p className="text-muted-foreground text-xs">
          Leaving an existing value empty clears it on Save.
        </p>
      </div>
      {draft.original && draft.original.factor_version.id !== draft.factor.active_version.id && (
        <label className="flex items-start gap-2 text-sm">
          <input
            type="checkbox"
            checked={draft.useCurrentDefinition}
            onChange={(event) =>
              update(draft.factor.id, 'useCurrentDefinition', event.target.checked)
            }
          />
          Explicitly reapply this value to the current definition
        </label>
      )}
      {kind === 'recorded' && (
        <>
          <div className="space-y-1">
            <Label htmlFor={`condition-provenance-${draft.factor.id}`}>
              Provenance (required for a value)
            </Label>
            <textarea
              id={`condition-provenance-${draft.factor.id}`}
              className={textareaClass}
              maxLength={2000}
              value={draft.provenance}
              onChange={(event) => update(draft.factor.id, 'provenance', event.target.value)}
            />
          </div>
          {draft.original && (
            <div className="space-y-1">
              <Label htmlFor={`condition-reason-${draft.factor.id}`}>
                Correction reason (required to change or clear)
              </Label>
              <textarea
                id={`condition-reason-${draft.factor.id}`}
                className={textareaClass}
                maxLength={2000}
                value={draft.reason}
                onChange={(event) => update(draft.factor.id, 'reason', event.target.value)}
              />
            </div>
          )}
        </>
      )}
    </fieldset>
  );
}
