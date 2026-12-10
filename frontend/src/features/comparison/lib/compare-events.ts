import {
  drawsRule,
  isFault,
  isUnrecognised,
  labelRank,
} from '@/components/charts/event-label-placement';
import type { MetricPanelEventBand } from '@/components/charts/metric-panel-option';
import type { KindedRunEventSummary } from '@/lib/api/endpoints/runs';
import { MS_PER_HOUR } from '@/lib/sample-elapsed-hours';
import { humanizeCode } from '@/lib/status';
import { eventTypeKey } from './compare-alignment';
import type { CohortAxisMode } from './compare-cohort';

export interface CohortRunEvents {
  runId: string;
  events: readonly KindedRunEventSummary[];
  /** Epoch ms of t = 0 in the frame the response drew this run's series in. Null contributes no events. */
  originMs: number | null;
  /** The event the run's hours count from when Compare aligns the runs to an event. The axis
   * title names it, so it draws nothing. */
  anchorEventId?: string | null;
}

/** Rank first, then code: the order of the runs never decides how an event is drawn. */
function outranks(kind: string, than: string): boolean {
  return (labelRank({ kind }) - labelRank({ kind: than }) || kind.localeCompare(than)) < 0;
}

/** For each event type, the kind an unrecognised event of that type takes from the other runs. */
function knownKinds(runs: readonly CohortRunEvents[]): Map<string, string> {
  const known = new Map<string, string>();
  for (const run of runs) {
    for (const { event_type, event_kind: kind } of run.events) {
      if (isUnrecognised({ kind })) continue;
      const key = eventTypeKey(event_type);
      const seen = known.get(key);
      if (seen === undefined || outranks(kind, seen)) known.set(key, kind);
    }
  }
  return known;
}

export function cohortEventBands(
  runs: readonly CohortRunEvents[],
  mode: CohortAxisMode
): MetricPanelEventBand[] {
  const spans = new Map<string, MetricPanelEventBand & { runIds: Set<string> }>();
  const marks = new Map<string, MetricPanelEventBand & { runIds: Set<string> }>();
  const known = knownKinds(runs);

  for (const run of runs) {
    for (const event of run.events) {
      if (!event.event_ts_utc || event.id === run.anchorEventId) continue;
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
      // The anchor matches types trimmed and lower-cased; bands group them the same way.
      const key = eventTypeKey(event.event_type);
      const kind = isUnrecognised({ kind: event.event_kind })
        ? (known.get(key) ?? event.event_kind)
        : event.event_kind;
      // An event drawn as a mark, or a contamination, is marked where it happened in each run:
      // a span would tint the plot between unrelated upsets.
      if (!drawsRule({ kind }) || isFault({ kind })) {
        const at = JSON.stringify([key, kind, hours]);
        const mark = marks.get(at);
        if (mark) mark.runIds.add(run.runId);
        else marks.set(at, { label, from: hours, to: hours, kind, runIds: new Set([run.runId]) });
        continue;
      }
      const span = spans.get(key);
      if (!span) {
        spans.set(key, { label, from: hours, to: hours, kind, runIds: new Set([run.runId]) });
      } else {
        span.from = Math.min(span.from, hours);
        span.to = Math.max(span.to, hours);
        span.runIds.add(run.runId);
        // A kind known in any run ranks the band, whichever run comes first.
        if (labelRank({ kind }) < labelRank(span)) span.kind = kind;
      }
    }
  }

  const placed = runs.filter((run) => mode === 'clock' || run.originMs !== null).length;
  return [...spans.values(), ...marks.values()]
    .map(({ runIds, ...band }) => ({ ...band, everyRun: runIds.size === placed }))
    .sort(
      (left, right) =>
        left.from - right.from ||
        left.label.localeCompare(right.label) ||
        (left.kind ?? '').localeCompare(right.kind ?? '')
    );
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
