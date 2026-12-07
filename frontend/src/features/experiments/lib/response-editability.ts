import type { BalanceMethodOption } from '@/lib/api/endpoints/balance-methods';
import type { ResponseDefinition } from '@/lib/api/endpoints/experiment-responses';
import {
  AnalysisScaleSchema,
  ResponseObjectiveSchema,
  ScientificSpecV1Schema,
} from '@/lib/validation/experiment-responses.schema';
import { balanceDraft, buildBalanceSpec, sameBalanceSpec } from './balance-drafts';

export function supportsResponseEditing(
  row: ResponseDefinition,
  balanceMethods: readonly BalanceMethodOption[]
): boolean {
  if (
    !ResponseObjectiveSchema.safeParse(row.objective).success ||
    !AnalysisScaleSchema.safeParse(row.analysis_scale).success
  )
    return false;
  if ('inputs' in row.active_spec) {
    const stored = row.active_spec.spec;
    const rebuilt = buildBalanceSpec(balanceDraft(stored), balanceMethods);
    return rebuilt.ok && sameBalanceSpec(stored, rebuilt.spec);
  }
  const parsed = ScientificSpecV1Schema.safeParse(row.active_spec.spec);
  return (
    parsed.success ||
    parsed.error.issues.every((issue) => issue.path.join('.') === 'calculation.parameters.fit')
  );
}
