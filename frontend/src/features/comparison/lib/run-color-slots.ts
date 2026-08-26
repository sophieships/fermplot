import { CHART_SLOT_COUNT, type ChartTheme } from '@/lib/chart-theme';

/**
 * Per-run colour slots for a comparison (rule 4 of `lib/chart-rules.ts`).
 *
 * A run's colour has to hold still: the overlay, the small multiples, the
 * legend and the summary table are four views of the same comparison, and a
 * reader carries "Run B is the green one" between them. Colouring by position
 * in the filtered series array -- what shipped -- repainted every run whenever
 * the metric filter changed, and made every single-series small multiple slot
 * zero.
 *
 * A slot is a position in the chart, not an identity: it is assigned when a run
 * is selected and freed when it is deselected, so a fresh comparison of two runs
 * is always chart-1 and chart-2 rather than whatever the last session left.
 */

/** More runs than slots wraps; the comparison cap is above the slot count. */
export const RUN_COLOR_SLOT_COUNT = CHART_SLOT_COUNT;

/**
 * The slot assignment for `runIds`, keeping what `previous` already gave a run
 * that is still selected and filling the gaps with the lowest free slot.
 *
 * Lowest free rather than next unused: deselecting the first of three runs frees
 * chart-1, and the next run selected should take it back rather than leave a
 * hole and reach for chart-4.
 */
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

/** Whether two assignments would colour every run the same way. */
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

/**
 * The colour a run is drawn in.
 *
 * A run the map has never heard of -- one the server returned that the view has
 * not assigned yet -- falls to the first slot rather than to no colour at all.
 */
export function runColor(
  theme: ChartTheme,
  slots: ReadonlyMap<string, number>,
  runId: string
): string {
  const slot = slots.get(runId) ?? 0;
  return theme.series[slot % theme.series.length];
}

/**
 * Whether a run's line is drawn dashed.
 *
 * A cohort holds twelve runs and the palette holds eight slots, so runs 7–12 reuse the
 * eight colours. A repeated colour has to be told apart by something, and line style is
 * the one channel a chart has left once colour means the run: 1.5px dashed 6 3, with the
 * dash stated on the run's own chip because it is not readable from a 12×3 swatch.
 */
export function runSlotIsDashed(slot: number): boolean {
  return slot >= RUN_COLOR_SLOT_COUNT;
}
