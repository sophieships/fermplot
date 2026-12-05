import { SERIES_LINE_DASHES, SERIES_LINE_WIDTH_PX } from '@/components/charts/metric-panel-option';
import { compareLevelOrder, type LevelOrder } from '@/features/experiments/lib/summary-plot-option';
import { CHART_SLOT_COUNT } from '@/lib/chart-theme';

// A run's slot holds still across the overlay, the panels, the legend and the table:
// colouring by position in the filtered series array repainted every run when the metric
// filter changed.

/** More runs than slots wraps onto the next dash; the comparison cap is above the slot count. */
export const RUN_COLOR_SLOT_COUNT = CHART_SLOT_COUNT;

/** Slots for `runIds`: a still-selected run keeps its slot; gaps take the lowest free slot. */
export function assignRunColorSlots(
  previous: ReadonlyMap<string, number>,
  runIds: readonly string[]
): Map<string, number> {
  const assigned = new Map<string, number>();
  const taken = new Set<number>();

  for (const runId of runIds) {
    const slot = previous.get(runId);
    if (slot === undefined || taken.has(slot) || assigned.has(runId)) continue;
    assigned.set(runId, slot);
    taken.add(slot);
  }

  for (const runId of runIds) {
    if (assigned.has(runId)) continue;
    let slot = 0;
    while (taken.has(slot)) slot += 1;
    assigned.set(runId, slot);
    taken.add(slot);
  }

  return assigned;
}

export function sameRunColorSlots(
  left: ReadonlyMap<string, number>,
  right: ReadonlyMap<string, number>
): boolean {
  if (left.size !== right.size) return false;
  for (const [runId, slot] of left) {
    if (right.get(runId) !== slot) return false;
  }
  return true;
}

export interface RunCondition {
  key: string;
  label: string;
  /** Per factor in name order: the numeric value, or the level text. */
  order: readonly LevelOrder[];
}

/** How a run is drawn: a palette slot, a dash, and the condition the slot stands for. */
export interface RunStyle {
  slot: number;
  dash: number;
  condition: string | null;
}

/** Overlay reserves dashes for metrics, so runs sharing a color step up in width. */
export function overlayRunLineWidth(dash: number): number {
  return SERIES_LINE_WIDTH_PX + dash;
}

const NO_CONDITION_LABEL = 'No condition';

function compareOrder(left: RunCondition, right: RunCondition): number {
  for (let index = 0; index < Math.max(left.order.length, right.order.length); index += 1) {
    const a = left.order[index];
    const b = right.order[index];
    if (a === b) continue;
    if (a === undefined) return -1;
    if (b === undefined) return 1;
    return compareLevelOrder(a, b);
  }
  return left.label.localeCompare(right.label);
}

/**
 * Runs that share a condition share a color and take a dash each, in selection order. That
 * needs two to eight conditions and no more replicates in one than there are dashes; any other
 * cohort keeps each run its own slot, and runs past the palette take the next dash.
 */
export function assignRunStyles(
  runIds: readonly string[],
  slots: ReadonlyMap<string, number>,
  conditions: ReadonlyMap<string, RunCondition>
): Map<string, RunStyle> {
  const dashCount = SERIES_LINE_DASHES.length;
  const groups = new Map<string, { condition: RunCondition | null; runIds: string[] }>();
  for (const runId of runIds) {
    const condition = conditions.get(runId) ?? null;
    const key = condition?.key ?? '';
    const group = groups.get(key) ?? { condition, runIds: [] };
    group.runIds.push(runId);
    groups.set(key, group);
  }
  const ordered = [...groups.values()].sort((left, right) =>
    left.condition && right.condition
      ? compareOrder(left.condition, right.condition)
      : Number(!left.condition) - Number(!right.condition)
  );
  const grouped =
    conditions.size > 0 &&
    ordered.length >= 2 &&
    ordered.length <= RUN_COLOR_SLOT_COUNT &&
    ordered.every((group) => group.runIds.length <= dashCount);

  const styles = new Map<string, RunStyle>();
  if (grouped) {
    ordered.forEach((group, slot) =>
      group.runIds.forEach((runId, dash) =>
        styles.set(runId, { slot, dash, condition: group.condition?.label ?? NO_CONDITION_LABEL })
      )
    );
    return styles;
  }
  for (const runId of runIds) {
    const slot = slots.get(runId) ?? 0;
    styles.set(runId, {
      slot: slot % RUN_COLOR_SLOT_COUNT,
      dash: Math.floor(slot / RUN_COLOR_SLOT_COUNT) % dashCount,
      condition: null,
    });
  }
  return styles;
}
