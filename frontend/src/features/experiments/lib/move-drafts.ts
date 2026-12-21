import type { ReferenceRun } from '@/lib/api/endpoints/experiment-actions';
import type { PlannedUnit } from '@/lib/api/endpoints/experiment-design';
import type { ExperimentDetail } from '@/lib/api/endpoints/experiments';
import type { RunSummary } from '@/lib/api/endpoints/runs';
import {
  type ExecutionMoveBatch,
  ExecutionMoveBatchSchema,
} from '@/lib/validation/experiment-actions.schema';
import { isExperimentEditable } from '@/lib/validation/experiments.schema';
import { type BindingDraft, confirmationBindingError, prepareBindings } from './binding-drafts';
import type { PreparedBatch } from './design-drafts';

export type MoveDraft = BindingDraft & {
  experimentId: string | null;
  experimentName: string;
  acknowledgeReference: boolean;
};
export type MoveReview = {
  parents: ExperimentDetail[];
  runs: RunSummary[];
  units: PlannedUnit[];
  references: Record<string, ReferenceRun[]>;
};
export function moveParentIds(rows: MoveDraft[]): string[] {
  return [
    ...new Set(
      rows
        .flatMap((row) => [row.run.experiment_id, row.experimentId])
        .filter((id): id is string => Boolean(id))
    ),
  ].sort();
}
export function prepareMoves(
  rows: MoveDraft[],
  reason: string,
  review: MoveReview
): PreparedBatch<ExecutionMoveBatch> {
  const bound = prepareBindings(rows);
  if (!bound.ok || !bound.body)
    return bound.ok ? { ok: false, errors: ['Choose runs and destinations.'] } : bound;
  const errors: string[] = [];
  const parents = new Map(review.parents.map((parent) => [parent.id, parent]));
  for (const row of rows) {
    const current = review.runs.find((run) => run.id === row.run.id);
    if (!current || current.experiment_id !== row.run.experiment_id)
      errors.push(`${row.run.name}: Its home changed. Review and explicitly update the source.`);
    if (current && ['running', 'archived'].includes(current.status))
      errors.push(`${row.run.name}: Only stopped, non-archived runs can move.`);
    if (!row.experimentId) errors.push(`${row.run.name}: Choose a destination experiment.`);
    for (const id of [row.run.experiment_id, row.experimentId])
      if (id && !isExperimentEditable(parents.get(id)))
        errors.push(`${row.run.name}: Both source and destination must be planned or active.`);
    if (row.unit) {
      const unit = review.units.find((item) => item.id === row.unit!.id);
      if (!unit || unit.retired_at)
        errors.push(`${row.run.name}: Choose an active destination unit.`);
      const error = unit && current && confirmationBindingError(unit, current);
      if (error) errors.push(`${row.run.name}: ${error}`);
      if (unit?.current_run_id && unit.current_run_id !== row.run.id) {
        const outgoing = rows.find((item) => item.run.id === unit.current_run_id);
        if (!outgoing || (outgoing.destination === 'existing' && outgoing.unit?.id === unit.id))
          errors.push(
            `${row.run.name}: The destination is occupied and its execution is not moving out.`
          );
      }
    }
    const overlap =
      row.experimentId &&
      review.references[row.experimentId]?.some((reference) => reference.run_id === row.run.id);
    if (overlap && !row.acknowledgeReference)
      errors.push(`${row.run.name}: Acknowledge removal of its destination reference.`);
  }
  if (errors.length) return { ok: false, errors };
  const body = {
    reason,
    expected_revisions: Object.fromEntries(
      review.parents.map((parent) => [parent.id, parent.record_revision])
    ),
    moves: bound.body.bindings.map((binding, index) => {
      const row = rows[index];
      return {
        ...binding,
        expected_home_experiment_id: row.run.experiment_id,
        experiment_id: row.experimentId,
        acknowledge_reference_removal: Boolean(
          row.experimentId &&
            review.references[row.experimentId]?.some(
              (reference) => reference.run_id === row.run.id
            ) &&
            row.acknowledgeReference
        ),
      };
    }),
  };
  const parsed = ExecutionMoveBatchSchema.safeParse(body);
  return parsed.success
    ? { ok: true, body: parsed.data, labels: bound.labels }
    : { ok: false, errors: parsed.error.issues.map((issue) => issue.message) };
}
