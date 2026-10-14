import type { MetricPanelEventBand } from '@/components/charts/metric-panel-option';
import { humanizeCode } from '@/lib/status';
import type { RunEventSummary } from '@/lib/validation/runs.schema';
import type { CohortAxisMode } from './compare-cohort';

const MS_PER_HOUR = 3_600_000;

export interface CohortRunEvents {
  runId: string;
  events: readonly RunEventSummary[];
  /**
   * Epoch ms of this run's t = 0: the anchor event's timestamp, else the run's persisted
   * origin (the same frame the response's points are in). Null contributes no events.
   */
  originMs: number | null;
}

/** Anchor timestamp per run, read off the response's `missing_anchor` warnings so bands share the curves' origin. */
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
      // An event type that humanises to nothing keeps its raw code.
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

export function bandsInDomain(
  bands: readonly MetricPanelEventBand[],
  domain: readonly [number, number] | null
): MetricPanelEventBand[] {
  if (!domain) return [];
  return bands.filter((band) => band.to >= domain[0] && band.from <= domain[1]);
}

/**
 * Clock-mode bands without the ones covering more than half the axis. A band runs from an event's
 * first to its last occurrence across the cohort, so for runs started weeks apart it tints the whole
 * plot and marks nothing.
 */
export function bandsNarrowerThanHalf(
  bands: readonly MetricPanelEventBand[],
  domain: readonly [number, number] | null
): MetricPanelEventBand[] {
  if (!domain) return [];
  const half = (domain[1] - domain[0]) / 2;
  return bands.filter((band) => band.to - band.from <= half);
}
