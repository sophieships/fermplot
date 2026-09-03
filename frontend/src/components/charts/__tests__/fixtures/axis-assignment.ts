import type { AxisId, PlotLayout, PlotLayoutAxis } from '@/lib/validation/plot-layout.schema';
import type { RunDataVariable } from '@/lib/validation/runs.schema';

// Test-only: the legacy one-axis-per-unit assignment, a fixture since #568 removed its caller.

const NO_UNIT_KEY = '—';

const MAX_AXES = 4;

function groupVariablesByUnit(
  variables: readonly RunDataVariable[]
): Map<string, RunDataVariable[]> {
  const groups = new Map<string, RunDataVariable[]>();

  for (const variable of variables) {
    const key = variable.unit ?? NO_UNIT_KEY;
    const group = groups.get(key);
    if (group) group.push(variable);
    else groups.set(key, [variable]);
  }

  return groups;
}

/** One axis per unit in first-seen order; units past the fourth fold into axis 4. */
export function defaultAxisAssignment(variables: readonly RunDataVariable[]): PlotLayout {
  const axes: PlotLayoutAxis[] = [];

  for (const [key, group] of groupVariablesByUnit(variables)) {
    const names = group.map((variable) => variable.variable_name);

    if (axes.length < MAX_AXES) {
      axes.push({
        id: (axes.length + 1) as AxisId,
        unit: key === NO_UNIT_KEY ? null : key,
        variables: names,
      });
      continue;
    }

    const overflow = axes[MAX_AXES - 1];
    overflow.variables.push(...names);
    overflow.mixed = true;
  }

  return { axes, hidden: [] };
}
