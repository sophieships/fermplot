import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { humanizeCode } from '@/lib/status';
import { textareaClass } from '@/lib/textarea-class';
import {
  DesignRoleSchema,
  ReplicateKindSchema,
  SampleRoleSchema,
} from '@/lib/validation/experiment-design.schema';
import { useAnalysisPlan } from '../hooks/use-analysis-plan';
import { controlLabel } from '../lib/analysis-plan-display';
import type { UnitDraft } from '../lib/design-drafts';
import { designSelectClass } from '../lib/design-utils';

export function NewControlNotice({ experimentId }: { experimentId: string }) {
  const plan = useAnalysisPlan(experimentId, 0, true);
  const current = plan.data?.data.current;
  return (
    <div role="alert" className="space-y-1 text-sm text-warning [overflow-wrap:anywhere]">
      {current && !plan.error && !plan.isPlaceholderData && (
        <p>Current control · {controlLabel(current.control)}</p>
      )}
      <p>
        Adding a control unit without planned factor values makes the control ambiguous. Set its
        planned values in Conditions.
      </p>
    </div>
  );
}

export function BindingNewUnitFields({
  draft,
  onChange,
}: {
  draft: UnitDraft;
  onChange: (draft: UnitDraft) => void;
}) {
  function update(field: keyof UnitDraft, value: string) {
    onChange({ ...draft, [field]: value });
  }
  return (
    <fieldset className="space-y-3 rounded-md border p-4">
      <legend className="px-1 text-sm font-medium">New planned unit</legend>
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1">
          <Label htmlFor={`bind-unit-label-${draft.key}`}>Unit label</Label>
          <Input
            id={`bind-unit-label-${draft.key}`}
            maxLength={120}
            value={draft.label}
            onChange={(event) => update('label', event.target.value)}
          />
        </div>
        <div className="space-y-1">
          <Label htmlFor={`bind-unit-order-${draft.key}`}>Order (optional)</Label>
          <Input
            id={`bind-unit-order-${draft.key}`}
            type="number"
            min={1}
            max={2147483647}
            step={1}
            placeholder="Append after existing units"
            value={draft.position}
            onChange={(event) => update('position', event.target.value)}
          />
        </div>
        {(
          [
            { field: 'sample_role', label: 'Sample role', values: SampleRoleSchema.options },
            { field: 'design_role', label: 'Design role', values: DesignRoleSchema.options },
            {
              field: 'replicate_kind',
              label: 'Replicate kind',
              values: ReplicateKindSchema.options,
            },
          ] as const
        ).map((select) => (
          <div key={select.field} className="space-y-1">
            <Label htmlFor={`bind-unit-${select.field}-${draft.key}`}>{select.label}</Label>
            <select
              id={`bind-unit-${select.field}-${draft.key}`}
              className={designSelectClass}
              required
              value={draft[select.field]}
              onChange={(event) => update(select.field, event.target.value)}
            >
              {select.field === 'sample_role' && (
                <option value="" disabled>
                  Choose a sample role
                </option>
              )}
              {select.values.map((value) => (
                <option key={value} value={value}>
                  {humanizeCode(value)}
                </option>
              ))}
            </select>
          </div>
        ))}
        {(
          [
            { field: 'block_label', label: 'Declared block' },
            { field: 'replicate_group', label: 'Replicate group' },
            { field: 'placement', label: 'Placement' },
          ] as const
        ).map((field) => (
          <div key={field.field} className="space-y-1">
            <Label htmlFor={`bind-unit-${field.field}-${draft.key}`}>{field.label}</Label>
            <Input
              id={`bind-unit-${field.field}-${draft.key}`}
              maxLength={120}
              value={draft[field.field]}
              onChange={(event) => update(field.field, event.target.value)}
            />
          </div>
        ))}
        <div className="space-y-1 sm:col-span-2">
          <Label htmlFor={`bind-unit-note-${draft.key}`}>Note</Label>
          <textarea
            id={`bind-unit-note-${draft.key}`}
            className={textareaClass}
            maxLength={10000}
            value={draft.note}
            onChange={(event) => update('note', event.target.value)}
          />
        </div>
      </div>
    </fieldset>
  );
}
