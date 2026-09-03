import { CHART_SLOT_COUNT, type ChartTheme } from '@/lib/chart-theme';

// A run's slot holds still across the overlay, the panels, the legend and the table:
// colouring by position in the filtered series array repainted every run when the metric
// filter changed.

/** More runs than slots wraps; the comparison cap is above the slot count. */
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

/** The run's colour; an unassigned run falls to the first slot rather than no colour. */
export function runColor(
  theme: ChartTheme,
  slots: ReadonlyMap<string, number>,
  runId: string
): string {
  const slot = slots.get(runId) ?? 0;
  return theme.series[slot % theme.series.length];
}

/** Runs 7–12 reuse the eight colours and are drawn dashed so a repeated colour is distinguishable. */
export function runSlotIsDashed(slot: number): boolean {
  return slot >= RUN_COLOR_SLOT_COUNT;
}
