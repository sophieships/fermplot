import type { PlannedUnit } from '@/lib/api/endpoints/experiment-design';
import type { RunSummary } from '@/lib/api/endpoints/runs';
import {
  BoundUnitCreateSchema,
  type ExecutionBindingBatch,
  ExecutionBindingBatchSchema,
} from '@/lib/validation/experiment-membership.schema';
import { type PreparedBatch, type UnitDraft, unitDraft } from './design-drafts';
import { confirmationBindingRefusals, designFieldLabels, nonblank } from './design-utils';

export const BINDING_LIMIT = 500;
export type BindingDraft = {
  run: RunSummary;
  destination: 'existing' | 'new' | '';
  unit: PlannedUnit | null;
  newUnit: UnitDraft;
};
export function bindingDraft(run: RunSummary): BindingDraft {
  return { run, destination: '', unit: null, newUnit: { ...unitDraft(), position: '' } };
}
export function runBindingLabel(run: Pick<RunSummary, 'name' | 'id'>): string {
  return run.name?.trim() || `Run ${run.id.slice(0, 8)}`;
}
export function confirmationBindingError(unit: PlannedUnit, run: RunSummary) {
  if (!unit.confirmation_status) return null;
  if (unit.confirmation_status === 'closed')
    return 'This prediction check is closed. Choose a different unit.';
  if (unit.confirmation_status === 'bound')
    return confirmationBindingRefusals.confirmation_already_bound;
  return run.status === 'draft' && run.experiment_id === null
    ? null
    : confirmationBindingRefusals.confirmation_requires_fresh_run;
}
export function prepareBindings(drafts: BindingDraft[]): PreparedBatch<ExecutionBindingBatch> {
  const labels = drafts.map((draft) => runBindingLabel(draft.run));
  const errors: string[] = [];
  const bindings = drafts.map((draft, index) => {
    if (!draft.destination || (draft.destination === 'existing' && !draft.unit))
      errors.push(
        `${labels[index]}: Choose an existing planned unit or create a new unit explicitly.`
      );
    if (draft.destination === 'existing') {
      const error = draft.unit && confirmationBindingError(draft.unit, draft.run);
      if (error) errors.push(`${labels[index]}: ${error}`);
      return { run_id: draft.run.id, unit_id: draft.unit?.id };
    }
    const unit = draft.newUnit;
    const binding = {
      run_id: draft.run.id,
      unit: {
        label: nonblank(unit.label),
        ...(unit.position.trim() ? { position: Number(unit.position) } : {}),
        sample_role: unit.sample_role,
        design_role: unit.design_role,
        replicate_kind: unit.replicate_kind,
        block_label: nonblank(unit.block_label),
        replicate_group: nonblank(unit.replicate_group),
        placement: nonblank(unit.placement),
        note: nonblank(unit.note),
      },
    };
    const checked = BoundUnitCreateSchema.safeParse(binding.unit);
    if (!checked.success)
      errors.push(
        ...checked.error.issues.map((issue) => {
          const field = String(issue.path.at(-1));
          return `${labels[index]} — ${designFieldLabels[field] ?? 'New unit'}: ${field === 'sample_role' && !unit.sample_role ? 'Choose a sample role.' : issue.message}`;
        })
      );
    return binding;
  });
  if (errors.length) return { ok: false, errors };
  const result = ExecutionBindingBatchSchema.safeParse({ bindings });
  if (!result.success)
    return {
      ok: false,
      errors: result.error.issues.slice(0, 100).map((issue) => {
        const index = typeof issue.path[1] === 'number' ? issue.path[1] : null;
        const field = String(issue.path.at(-1));
        return `${index === null ? 'Batch' : labels[index]}${designFieldLabels[field] ? ` — ${designFieldLabels[field]}` : ''}: ${issue.message}`;
      }),
    };
  return { ok: true, body: result.data, labels };
}
