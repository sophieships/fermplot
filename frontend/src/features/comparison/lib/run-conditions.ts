import type { FactorUnitLabels } from '@/features/experiments/lib/factor-unit-label';
import {
  conditionText,
  levelKey,
  levelOrder,
} from '@/features/experiments/lib/summary-plot-option';
import type { Condition } from '@/lib/api/endpoints/experiment-design';
import type { SummaryPlotCondition } from '@/lib/api/endpoints/study-results';
import type { RunCondition } from '@/lib/run-styles';

export interface RunUnitAssignments {
  runId: string;
  assignments: readonly Condition[];
}

/** Planned values where a factor has them, else recorded ones; a run with neither has none. */
export function runConditions(
  bound: readonly RunUnitAssignments[],
  units: FactorUnitLabels
): Map<string, RunCondition> {
  const conditions = new Map<string, RunCondition>();
  for (const { runId, assignments } of bound) {
    const byFactor = new Map<string, Condition>();
    for (const assignment of assignments) {
      if (assignment.kind !== 'planned' && assignment.kind !== 'recorded') continue;
      const held = byFactor.get(assignment.factor_id);
      if (!held || (held.kind === 'recorded' && assignment.kind === 'planned'))
        byFactor.set(assignment.factor_id, assignment);
    }
    const levels: SummaryPlotCondition[] = [...byFactor.values()]
      .map((assignment) => ({
        factor_version_id: assignment.factor_version.id,
        factor_name: assignment.factor_version.name,
        value_numeric: assignment.value_numeric,
        value_categorical: assignment.value_categorical,
        unit_id: assignment.factor_version.unit_id,
        dimensionless: assignment.factor_version.dimensionless,
      }))
      .sort(
        (left, right) =>
          Number(left.factor_name > right.factor_name) -
          Number(left.factor_name < right.factor_name)
      );
    if (levels.length === 0) continue;
    conditions.set(runId, {
      key: JSON.stringify(levels.map(levelKey)),
      label: levels.map((level) => conditionText(level, '', units)).join(' · '),
      order: levels.map(levelOrder),
    });
  }
  return conditions;
}
