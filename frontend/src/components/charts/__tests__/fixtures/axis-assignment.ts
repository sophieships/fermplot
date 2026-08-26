import type { AxisId, PlotLayout, PlotLayoutAxis } from '@/lib/validation/plot-layout.schema';
import type { RunDataVariable } from '@/lib/validation/runs.schema';

/**
 * A plausible `PlotLayout` for a run, for the tests that need one.
 *
 * This was production code: `run-time-series-layout.ts` exported it, and the plot builder
 * called it to seed a reader's stored layout with one axis per unit. #568 deleted the plot
 * builder — the panel grid gives each metric its own axis, and Overlay states its axis
 * group explicitly — which left the function with no caller outside this folder.
 *
 * It is a fixture now rather than deleted, because the chart, the option builder and the
 * export are all still live and all take a layout: what the tests needed from it was never
 * "assert this assignment", it was "give me a layout for `fourUnitRun`". Kept here, that
 * is what it plainly is; kept in the module, it read as a rule the product still applies.
 */

/** Unit-group key for variables the backend delivers without a unit. */
const NO_UNIT_KEY = '—';

/** The legacy app had four y-axis pickers, and that cap is what carried over. */
const MAX_AXES = 4;

/** Groups variables by unit in first-seen order; a missing unit keys as {@link NO_UNIT_KEY}. */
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
