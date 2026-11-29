'use client';

import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Button } from '@/components/ui/button';
import type { DesignCatalogUnit } from '@/lib/validation/experiment-design.schema';
import type { FactorDraft } from '../lib/design-drafts';
import { textareaClass } from '@/lib/textarea-class';
import { designSelectClass } from '../lib/design-utils';

export function FactorDraftEditor({
  draft,
  index,
  units,
  update,
  onRemove,
}: {
  draft: FactorDraft;
  index: number;
  units: readonly DesignCatalogUnit[];
  update: (key: string, field: keyof FactorDraft, value: string | boolean) => void;
  onRemove: () => void;
}) {
  return (
    <fieldset className="rounded-md border bg-card p-4">
      <legend className="px-1 text-sm font-medium">
        {draft.original?.name || `New factor ${index + 1}`}
        {draft.retire ? ' — will retire' : ''}
      </legend>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <div className="space-y-1">
          <Label htmlFor={`factor-name-${draft.key}`}>Name</Label>
          <Input
            id={`factor-name-${draft.key}`}
            required
            maxLength={120}
            disabled={draft.retire}
            value={draft.name}
            onChange={(event) => update(draft.key, 'name', event.target.value)}
          />
        </div>
        <div className="space-y-1">
          <Label htmlFor={`factor-kind-${draft.key}`}>Type</Label>
          <select
            id={`factor-kind-${draft.key}`}
            required
            disabled={draft.retire || Boolean(draft.original)}
            className={designSelectClass}
            value={draft.kind}
            onChange={(event) => update(draft.key, 'kind', event.target.value)}
          >
            <option value="" disabled>
              Choose a type
            </option>
            <option value="numeric">Numeric</option>
            <option value="categorical">Categorical</option>
          </select>
        </div>
        <div className="space-y-1">
          <Label htmlFor={`factor-order-${draft.key}`}>Order</Label>
          <Input
            id={`factor-order-${draft.key}`}
            type="number"
            min={1}
            max={2147483647}
            step={1}
            required
            disabled={draft.retire}
            value={draft.position}
            onChange={(event) => update(draft.key, 'position', event.target.value)}
            className="font-mono"
          />
        </div>
        {draft.kind === 'numeric' && (
          <div className="space-y-1 sm:col-span-2">
            <Label htmlFor={`factor-unit-${draft.key}`}>Canonical unit or dimensionless</Label>
            <select
              id={`factor-unit-${draft.key}`}
              required
              disabled={draft.retire}
              value={draft.unitChoice}
              onChange={(event) => update(draft.key, 'unitChoice', event.target.value)}
              className={designSelectClass}
            >
              <option value="" disabled>
                Choose explicitly
              </option>
              <option value="dimensionless">Dimensionless</option>
              {units
                .filter((unit) => unit.base_unit_id === null)
                .map((unit) => (
                  <option key={unit.id} value={unit.id}>
                    {unit.symbol} — {unit.name}
                  </option>
                ))}
            </select>
          </div>
        )}
        {draft.kind === 'categorical' && (
          <div className="space-y-1 sm:col-span-2">
            <Label htmlFor={`factor-levels-${draft.key}`}>Approved levels, one per line</Label>
            <textarea
              id={`factor-levels-${draft.key}`}
              className={textareaClass}
              required
              disabled={draft.retire}
              value={draft.levels}
              onChange={(event) => update(draft.key, 'levels', event.target.value)}
            />
            <p className="text-muted-foreground text-xs">
              Case-sensitive; up to 100 unique levels, 120 characters each.
            </p>
          </div>
        )}
      </div>
      <div className="mt-3 flex flex-wrap gap-2">
        {draft.original ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => update(draft.key, 'retire', !draft.retire)}
          >
            {draft.retire ? 'Undo retirement' : 'Retire factor'}
          </Button>
        ) : (
          <Button type="button" variant="ghost" size="sm" onClick={onRemove}>
            Remove new factor
          </Button>
        )}
      </div>
    </fieldset>
  );
}
