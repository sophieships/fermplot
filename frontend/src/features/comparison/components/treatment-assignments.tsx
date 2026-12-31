import { Link } from '@tanstack/react-router';
import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import { treatmentExperimentId } from '../lib/compare-treatments';

export function TreatmentAssignments({ comparison }: { comparison: RunComparisonResponse }) {
  const treatments = comparison.treatments ?? [];
  const separate = treatments.filter(({ kind }) => kind !== 'planned');
  if (!separate.length) return null;
  const experiment = treatmentExperimentId(comparison);
  const factors = treatments.find(({ kind }) => kind === 'planned')?.factor_values ?? [];
  return (
    <ul className="mt-2 space-y-1 text-xs" aria-label="Runs shown separately">
      {separate.map(({ id, label, kind, factor_values }) => {
        const missing = factors.filter(
          (factor) => !factor_values.some((value) => value.factor_id === factor.factor_id)
        );
        const reason =
          kind === 'reference_run'
            ? 'Reference run'
            : kind === 'retired_unit'
              ? 'Planned unit retired'
              : kind === 'no_binding'
                ? 'No planned unit assigned'
                : missing.length
                  ? 'No planned value for ' + missing.map((f) => f.factor_name).join(', ')
                  : 'Planned values incomplete';
        const conditions = kind === 'incomplete_planned_values';
        return (
          <li key={id} className="flex flex-wrap items-center gap-x-2">
            <span>
              {label} · {reason}
            </span>
            {experiment && kind !== 'reference_run' && (
              <Link
                className="inline-flex min-h-6 items-center text-primary underline underline-offset-4"
                to="/experiments/$id"
                params={{ id: experiment }}
                search={{ tab: conditions ? 'conditions' : 'runs' }}
              >
                {conditions ? 'Set planned values' : 'Assign run'}
              </Link>
            )}
          </li>
        );
      })}
    </ul>
  );
}
