import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { humanizeCode } from '@/lib/status';
import { textareaClass } from '@/lib/textarea-class';
import {
  DesignRoleSchema,
  ReplicateKindSchema,
  SampleRoleSchema,
} from '@/lib/validation/experiment-design.schema';
import type { UnitDraft } from '../lib/design-drafts';
import { designSelectClass, plannedUnitLabel } from '../lib/design-utils';

export function UnitDraftEditor({
  draft,
  index,
  update,
  onRemove,
}: {
  draft: UnitDraft;
  index: number;
  update: (key: string, field: keyof UnitDraft, value: string | boolean) => void;
  onRemove: () => void;
}) {
  const committed = Boolean(draft.original?.confirmation_status);
  return (
    <fieldset className="rounded-md border bg-card p-4">
      <legend className="px-1 text-sm font-medium">
        {draft.original ? plannedUnitLabel(draft.original) : `New unit ${index + 1}`}
        {draft.retire ? ' — will retire' : ''}
      </legend>
      {committed && (
        <p className="mb-3 text-xs text-muted-foreground">
          The saved prediction fixes the roles, block, whole plot and replicates.
        </p>
      )}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <div className="space-y-1">
          <Label htmlFor={`unit-label-${draft.key}`}>Label</Label>
          <Input
            id={`unit-label-${draft.key}`}
            maxLength={120}
            disabled={draft.retire}
            value={draft.label}
            onChange={(event) => update(draft.key, 'label', event.target.value)}
          />
        </div>
        <div className="space-y-1">
          <Label htmlFor={`unit-position-${draft.key}`}>Order</Label>
          <Input
            id={`unit-position-${draft.key}`}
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
        {(
          [
            {
              field: 'sample_role',
              label: 'Sample role',
              values: SampleRoleSchema.options,
            },
            {
              field: 'design_role',
              label: 'Design role',
              values: DesignRoleSchema.options,
            },
            {
              field: 'replicate_kind',
              label: 'Replicate kind',
              values: ReplicateKindSchema.options,
            },
          ] as const
        ).map((select) => {
          const value = draft[select.field];
          const stored = draft.original?.[select.field];
          const inherited = select.field === 'sample_role' && stored === 'unclassified';
          const unknown =
            stored !== undefined && !inherited && !select.values.some((known) => known === stored);
          return (
            <div key={select.field} className="space-y-1">
              <Label htmlFor={`unit-${select.field}-${draft.key}`}>{select.label}</Label>
              <select
                id={`unit-${select.field}-${draft.key}`}
                className={designSelectClass}
                // An unknown stored value is sent only if changed, so it must not block a save.
                required={!unknown}
                disabled={draft.retire || committed}
                value={value}
                onChange={(event) => update(draft.key, select.field, event.target.value)}
              >
                {select.field === 'sample_role' && !(unknown && stored === '') && (
                  <option value="" disabled>
                    Choose explicitly
                  </option>
                )}
                {inherited && <option value="unclassified">Unclassified (inherited)</option>}
                {unknown && <option value={stored}>Unknown</option>}
                {select.values.map((value) => (
                  <option key={value} value={value}>
                    {humanizeCode(value)}
                  </option>
                ))}
              </select>
            </div>
          );
        })}
        {(
          [
            { field: 'block_label', label: 'Declared block' },
            { field: 'whole_plot_label', label: 'Whole-plot label' },
            { field: 'replicate_group', label: 'Replicate group' },
            { field: 'placement', label: 'Placement' },
          ] as const
        ).map((field) => (
          <div key={field.field} className="space-y-1">
            <Label htmlFor={`unit-${field.field}-${draft.key}`}>{field.label}</Label>
            <Input
              id={`unit-${field.field}-${draft.key}`}
              maxLength={120}
              disabled={draft.retire || (committed && field.field !== 'placement')}
              value={draft[field.field]}
              onChange={(event) => update(draft.key, field.field, event.target.value)}
            />
          </div>
        ))}
        <div className="space-y-1 sm:col-span-2 lg:col-span-3">
          <Label htmlFor={`unit-note-${draft.key}`}>Note</Label>
          <textarea
            id={`unit-note-${draft.key}`}
            className={textareaClass}
            maxLength={10000}
            disabled={draft.retire}
            value={draft.note}
            onChange={(event) => update(draft.key, 'note', event.target.value)}
          />
        </div>
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        {draft.original ? (
          <>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={Boolean(draft.original.current_run_id)}
              onClick={() => update(draft.key, 'retire', !draft.retire)}
            >
              {draft.retire ? 'Undo retirement' : 'Retire unit'}
            </Button>
            {draft.retire && draft.original.confirmation_status === 'awaiting_run' && (
              <p role="alert" className="text-sm text-warning">
                Retiring this unit permanently closes its prediction check.
              </p>
            )}
            {draft.original.current_run_id && (
              <p className="text-muted-foreground text-xs">
                This unit has an execution and cannot be retired while bound.
              </p>
            )}
          </>
        ) : (
          <Button type="button" variant="ghost" size="sm" onClick={onRemove}>
            Remove new unit
          </Button>
        )}
      </div>
    </fieldset>
  );
}
