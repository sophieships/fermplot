import type { MetricPanelEventBand } from '@/components/charts/metric-panel-option';
import { humanizeCode } from '@/lib/status';
import type { RunEventSummary } from '@/lib/validation/runs.schema';
import type { CohortAxisMode } from './compare-cohort';

/**
 * Run events across a cohort, as one band per event type (#569).
 *
 * On Run detail an event is a rule. Six runs induced at different times would be six
 * orange rules on every panel of the grid, which is not six facts — it is one fact, the
 * spread. So each event type becomes the band its cohort spans, labelled once, and the
 * leading edge is where the earliest run in the cohort did it.
 */

const MS_PER_HOUR = 3_600_000;

/** One run's events, with the origin its measurements are plotted from. */
export interface CohortRunEvents {
  runId: string;
  events: readonly RunEventSummary[];
  /**
   * Epoch ms of this run's t = 0, matching the alignment.
   *
   * The anchor event's timestamp when the server found one, and the run's own start when
   * it did not — which is the same fallback the response's points took
   * (`backend/app/api/endpoints/runs.py`: a run absent from `anchor_by_run` keeps its raw
   * `time_hours`). Null when neither is known, and then the run contributes no events at
   * all rather than events at a guessed origin.
   */
  originMs: number | null;
}

/**
 * The anchor timestamp for each run, or null where the server said it could not find one.
 *
 * Read off the response's `missing_anchor` warnings rather than re-queried: the server
 * already decided, per run, whether the anchor applied, and asking a second source would
 * put the bands on an origin the curves were not drawn against.
 */
export function runsMissingAnchor(
  warnings: readonly { code: string; detail: Record<string, unknown> }[]
): Set<string> {
  const missing = new Set<string>();
  for (const warning of warnings) {
    if (warning.code !== 'missing_anchor') continue;
    const runId = warning.detail.run_id;
    if (typeof runId === 'string') missing.add(runId);
  }
  return missing;
}

/**
 * One band per event type, spanning the cohort.
 *
 * Bands are returned in the order the earliest of them occurs, so the panel's labels read
 * left to right in process order rather than in whatever order the runs were added.
 */
export function cohortEventBands(
  runs: readonly CohortRunEvents[],
  mode: CohortAxisMode
): MetricPanelEventBand[] {
  const spans = new Map<string, { label: string; from: number; to: number }>();

  for (const run of runs) {
    for (const event of run.events) {
      if (!event.event_ts_utc) continue;
      const at = Date.parse(event.event_ts_utc);
      if (!Number.isFinite(at)) continue;
      let hours: number;
      if (mode === 'clock') {
        hours = at / MS_PER_HOUR;
      } else {
        if (run.originMs === null) continue;
        hours = (at - run.originMs) / MS_PER_HOUR;
      }
      // An event type that humanises to nothing is still a real event at a real time: it
      // keeps its raw code rather than an unlabelled band.
      const label = humanizeCode(event.event_type) || event.event_type;
      const span = spans.get(event.event_type);
      if (!span) spans.set(event.event_type, { label, from: hours, to: hours });
      else {
        span.from = Math.min(span.from, hours);
        span.to = Math.max(span.to, hours);
      }
    }
  }

  return [...spans.values()].sort((left, right) => left.from - right.from);
}

/** The bands inside the plotted domain. A band off the axis rescales nothing and says less. */
export function bandsInDomain(
  bands: readonly MetricPanelEventBand[],
  domain: readonly [number, number] | null
): MetricPanelEventBand[] {
  if (!domain) return [];
  return bands.filter((band) => band.to >= domain[0] && band.from <= domain[1]);
}
