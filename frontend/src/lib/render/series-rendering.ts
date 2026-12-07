import type { FlaggedPoint } from '@/components/charts/flagged-markers';
import type { MetricPanelEventBand } from '@/components/charts/metric-panel-option';
import type {
  ProcessPhase,
  RunComparisonMissingReason,
  RunEventSummary,
} from '@/lib/api/endpoints/runs';
import { gapAwareSeries } from '@/lib/chart-rules';
import { formatMeasurementValue, NO_VALUE } from '@/lib/format-measurement';
import { formatTimestampIn } from '@/lib/format-timestamp';
import {
  assignRunColorSlots,
  assignRunStyles,
  NO_CONDITION_LABEL,
  paletteRunStyle,
  type RunCondition,
  type RunStyle,
} from '@/lib/run-styles';
import { frameAxisName } from '@/lib/series-identity';
import { humanizeCode } from '@/lib/status';
import { formatMetricLabel, formatUnitSymbol } from '@/lib/units';
import type { SeriesEvidence, SeriesPayload } from '@/lib/validation/artifacts.schema';
import type { Quality } from '@/lib/validation/common.schema';
import type {
  RenderChart,
  RenderChartSeries,
  RenderColumn,
  RenderFact,
  RenderNotice,
  RenderOptions,
  RenderTable,
} from './artifact-rendering';
import { blockedStatus, cautionStatus, neutralStatus, qualityStatus } from './render-status';

const MS_PER_HOUR = 3_600_000;

const MISSING_SERIES_REASONS: Record<RunComparisonMissingReason, string> = {
  no_numeric_measurements: 'no numeric observation passed the selection',
  missing_anchor: 'the run has no anchor event for this alignment',
  missing_absolute_timestamps: 'the observations carry no absolute timestamps',
  ineligible_observations: 'its observations are not eligible for a scientific read',
};

function chartKey(series: SeriesEvidence): string {
  return `${series.variable_name} ${series.unit ?? ''}`;
}

function flaggedPoints(series: SeriesEvidence): FlaggedPoint[] {
  const flagged: FlaggedPoint[] = [];
  series.qualities.forEach((quality, index) => {
    if (quality === 'good') return;
    flagged.push({ hours: series.times[index], value: series.values[index], quality });
  });
  return flagged;
}

/** Two runs sharing a label would share a series name, which ECharts resolves by drawing
 *  one curve over the other, so a repeated label is numbered in capture order. */
function seriesName(series: SeriesEvidence, members: readonly SeriesEvidence[]): string {
  const sharing = members.filter((entry) => entry.run_label === series.run_label);
  if (sharing.length < 2) return series.run_label;
  return `${series.run_label} (${sharing.indexOf(series) + 1})`;
}

function chartSeries(
  series: SeriesEvidence,
  style: Pick<RunStyle, 'slot' | 'dash'>,
  condition: string | null,
  conditionKey: string | undefined,
  members: readonly SeriesEvidence[]
): RenderChartSeries {
  const stored = series.times.map(
    (time, index) => [time, series.values[index]] as [number, number | null]
  );
  const { points, gapSpans } = gapAwareSeries(stored, series.gap_after);
  return {
    seriesId: series.series_id,
    runId: series.run_id,
    name: seriesName(series, members),
    slot: style.slot,
    dash: style.dash,
    condition,
    conditionKey,
    points,
    gapSpans,
    flaggedPoints: flaggedPoints(series),
  };
}

function conditionDashes(
  members: readonly SeriesEvidence[],
  styles: ReadonlyMap<string, RunStyle>
): Pick<RunStyle, 'slot' | 'dash'>[] {
  const usedBySlot = new Map<number, Set<number>>();
  for (const { run_id } of members) {
    const { slot, dash } = styles.get(run_id)!;
    const used = usedBySlot.get(slot) ?? new Set<number>();
    used.add(dash);
    usedBySlot.set(slot, used);
  }

  const seen = new Set<string>();
  return members.map(({ run_id }) => {
    const { slot, dash } = styles.get(run_id)!;
    if (!seen.has(run_id)) {
      seen.add(run_id);
      return { slot, dash };
    }
    const used = usedBySlot.get(slot)!;
    let next = dash + 1;
    while (used.has(next)) next += 1;
    used.add(next);
    return { slot, dash: next };
  });
}

function domain(members: readonly SeriesEvidence[]): [number, number] {
  const times = members.flatMap((series) => series.times);
  if (times.length === 0) return [0, 1];
  const low = Math.min(...times);
  const high = Math.max(...times);
  return low === high ? [low, low + 1] : [low, high];
}

/**
 * Hour zero of one run's view: 0 in the absolute frame, else its anchor or its origin; null when the
 * run or a parseable time is missing.
 */
function runZeroMs(payload: SeriesPayload, runId: string): number | null {
  const context = payload.runs.find((entry) => entry.run_id === runId);
  if (!context) return null;
  if (context.view.frame === 'absolute') return 0;
  const zero = context.view.anchor_ts_utc ?? context.view.run_origin_ts_utc;
  if (zero === null) return null;
  const parsed = Date.parse(zero);
  return Number.isFinite(parsed) ? parsed : null;
}

/**
 * One band per event type, spanning where that event falls across the runs on the chart.
 * A cohort anchored to its own origins puts the same act at different hours, so a single
 * rule would claim it happened at one time in every run.
 */
function eventBands(
  payload: SeriesPayload,
  members: readonly SeriesEvidence[]
): MetricPanelEventBand[] {
  if (payload.events === null) return [];
  const spans = new Map<string, { from: number; to: number }>();
  const runIds = new Set(members.map((series) => series.run_id));
  for (const [runId, events] of Object.entries(payload.events)) {
    if (!runIds.has(runId)) continue;
    const zero = runZeroMs(payload, runId);
    if (zero === null) continue;
    for (const event of events as RunEventSummary[]) {
      if (!event.event_ts_utc) continue;
      const at = Date.parse(event.event_ts_utc);
      if (!Number.isFinite(at)) continue;
      const hours = (at - zero) / MS_PER_HOUR;
      const label = humanizeCode(event.event_type) || event.event_type;
      const known = spans.get(label);
      spans.set(
        label,
        known
          ? { from: Math.min(known.from, hours), to: Math.max(known.to, hours) }
          : { from: hours, to: hours }
      );
    }
  }
  return [...spans.entries()]
    .map(([label, span]) => ({ label, ...span }))
    .sort((left, right) => left.from - right.from);
}

/**
 * Where a phase falls on this chart's axis. A phase timed only in its own run's hours is
 * on the axis only when the axis is that run's hours; anywhere else it is dropped rather
 * than drawn at an hour it does not mean.
 */
function phaseHours(
  hours: number | null | undefined,
  timestamp: string | null | undefined,
  frame: SeriesEvidence['frame'],
  zero: number | null
): number | null {
  if (timestamp && zero !== null) {
    const at = Date.parse(timestamp);
    if (Number.isFinite(at)) return (at - zero) / MS_PER_HOUR;
  }
  if (frame === 'run_relative' && hours != null && Number.isFinite(hours)) return hours;
  return null;
}

/** One band per phase type, spanning where that phase falls across the runs on the chart. */
function phaseBands(
  payload: SeriesPayload,
  members: readonly SeriesEvidence[]
): MetricPanelEventBand[] {
  if (payload.phases === null) return [];
  const spans = new Map<string, { from: number; to: number }>();
  const runIds = new Set(members.map((series) => series.run_id));
  for (const [runId, phases] of Object.entries(payload.phases)) {
    if (!runIds.has(runId)) continue;
    const context = payload.runs.find((entry) => entry.run_id === runId);
    if (!context) continue;
    const zero = runZeroMs(payload, runId);
    for (const phase of phases as ProcessPhase[]) {
      const from = phaseHours(phase.start_time_hours, phase.start_ts_utc, context.view.frame, zero);
      const to = phaseHours(phase.end_time_hours, phase.end_ts_utc, context.view.frame, zero);
      if (from === null || to === null || to <= from) continue;
      const label = humanizeCode(phase.phase_type) || phase.phase_type;
      const known = spans.get(label);
      spans.set(
        label,
        known ? { from: Math.min(known.from, from), to: Math.max(known.to, to) } : { from, to }
      );
    }
  }
  return [...spans.entries()]
    .map(([label, span]) => ({ label, ...span }))
    .sort((left, right) => left.from - right.from);
}

function conditionLabel({ label, order }: NonNullable<SeriesEvidence['run_condition']>): string {
  const levels = label.split(' · ');
  if (levels.length !== order.length) return label;
  return levels
    .map((level, index) =>
      typeof order[index] === 'number' ? level.replace(/ dimensionless$/, '') : level
    )
    .join(' · ');
}

export function seriesCharts(payload: SeriesPayload): RenderChart[] {
  const groups = new Map<string, SeriesEvidence[]>();
  const conditions = new Map<string, RunCondition>();
  const labels = new Map<string, string>();
  const plottedRuns = new Set<string>();
  for (const series of payload.series) {
    plottedRuns.add(series.run_id);
    if (series.run_condition) {
      const { key, order } = series.run_condition;
      const groupLabel = labels.get(key) ?? conditionLabel(series.run_condition);
      labels.set(key, groupLabel);
      conditions.set(series.run_id, { key, label: groupLabel, order });
    }
    const key = chartKey(series);
    const known = groups.get(key);
    if (known) known.push(series);
    else groups.set(key, [series]);
  }
  const cohort = [...plottedRuns];
  const cohortStyles = conditions.size
    ? assignRunStyles(cohort, assignRunColorSlots(new Map(), cohort), conditions)
    : null;
  return [...groups.entries()].map(([key, members]) => {
    const first = members[0];
    const absolute = first.frame === 'absolute';
    const styles = cohortStyles
      ? conditionDashes(members, cohortStyles)
      : members.map((_, index) => paletteRunStyle(index));
    return {
      key,
      metricName: first.variable_display_name,
      metricLabel: formatMetricLabel(first.variable_display_name, formatUnitSymbol(first.unit)),
      unit: first.unit,
      frame: first.frame,
      anchorEventType: first.anchor_event_type,
      xAxisLabel: frameAxisName(first.frame, first.anchor_event_type),
      xDomain: domain(members),
      xMode: absolute ? ('clock' as const) : ('relative' as const),
      clockOriginMs: absolute ? 0 : null,
      series: members.map((series, index) => {
        const condition = conditions.get(series.run_id);
        return chartSeries(
          series,
          styles[index],
          condition?.label ?? (cohortStyles ? NO_CONDITION_LABEL : null),
          condition?.key ?? (cohortStyles ? '' : undefined),
          members
        );
      }),
      eventBands: eventBands(payload, members),
      phaseBands: phaseBands(payload, members),
    };
  });
}

/** Where one reading came from, without the stored identities: a row of a table is not
 *  the place to read a UUID out of. */
function originLabel(origin: SeriesEvidence['observation_origins'][number]): string {
  if (origin.kind === 'source_cell') return `${origin.column_name} row ${origin.row_index}`;
  if (origin.kind === 'assay_result') return 'Assay sample';
  return 'Manual entry';
}

const ELAPSED_HOURS_DECIMALS = 2;

interface RetainedPoint {
  key: string;
  runLabel: string;
  hours: number;
  timestamp: string;
  value: number;
  quality: Quality;
  gapAfter: boolean;
  origin: string;
}

function retainedPoints(
  payload: SeriesPayload,
  chart: RenderChart,
  options: RenderOptions
): RetainedPoint[] {
  return payload.series
    .filter((series) => chartKey(series) === chart.key)
    .flatMap((series) =>
      series.times.map((time, index) => {
        const timestamp = series.timestamps[index];
        return {
          key: `${series.series_id}:${index}`,
          runLabel: series.run_label,
          hours: time,
          timestamp:
            timestamp === null
              ? NO_VALUE
              : formatTimestampIn(timestamp, options.timeZone, { seconds: true }),
          value: series.values[index],
          quality: series.qualities[index],
          gapAfter: series.gap_after[index],
          origin: originLabel(series.observation_origins[index]),
        };
      })
    );
}

/**
 * Every retained point of one chart, with the stored number beside its presentation. A
 * column whose every row carries the same default is left out rather than repeated.
 */
export function retainedPointTable(
  payload: SeriesPayload,
  chart: RenderChart,
  options: RenderOptions
): RenderTable {
  const points = retainedPoints(payload, chart, options);
  const flagged = points.some((point) => point.quality !== 'good');
  const gapped = points.some((point) => point.gapAfter);
  const origins = new Set(points.map((point) => point.origin)).size > 1;

  const columns: RenderColumn[] = [
    { key: 'run', label: 'Run', unit: null, numeric: false },
    {
      key: 'time',
      label: chart.xMode === 'clock' ? 'Hours since epoch' : 'Elapsed hours',
      unit: null,
      numeric: true,
    },
    { key: 'timestamp', label: 'Timestamp', unit: null, numeric: false },
    { key: 'value', label: chart.metricLabel, unit: null, numeric: true },
    ...(flagged ? [{ key: 'quality', label: 'Quality', unit: null, numeric: false }] : []),
    ...(gapped ? [{ key: 'gap', label: 'Gap', unit: null, numeric: false }] : []),
    ...(origins ? [{ key: 'origin', label: 'Origin', unit: null, numeric: false }] : []),
  ];

  const rows = points.map((point) => ({
    key: point.key,
    cells: [
      { text: point.runLabel, value: null, detail: null, status: null },
      {
        text: point.hours.toFixed(ELAPSED_HOURS_DECIMALS),
        value: point.hours,
        detail: null,
        status: null,
      },
      { text: point.timestamp, value: null, detail: null, status: null },
      { text: formatMeasurementValue(point.value), value: point.value, detail: null, status: null },
      ...(flagged
        ? [
            {
              text: '',
              value: null,
              detail: null,
              status: point.quality === 'good' ? null : qualityStatus(point.quality),
            },
          ]
        : []),
      ...(gapped
        ? [
            {
              text: '',
              value: null,
              detail: null,
              status: point.gapAfter
                ? cautionStatus('Gap', 'The next reading is not continuous with this one')
                : null,
            },
          ]
        : []),
      ...(origins ? [{ text: point.origin, value: null, detail: null, status: null }] : []),
    ],
  }));

  return { caption: `Data points: ${chart.metricLabel}`, columns, rows };
}

const FRAME_LABELS: Record<SeriesEvidence['frame'], string> = {
  run_relative: 'Elapsed hours from each run’s own start',
  anchor_relative: 'Elapsed hours from the anchor event',
  absolute: 'Clock time',
};

export function seriesFacts(payload: SeriesPayload): RenderFact[] {
  const frames = [...new Set(payload.series.map((series) => FRAME_LABELS[series.frame]))];
  const units = [
    ...new Set(payload.series.map((series) => formatUnitSymbol(series.unit) ?? 'none')),
  ];
  const runLabels = new Map(payload.series.map((series) => [series.run_id, series.run_label]));
  const named = payload.input_revisions.flatMap((revision) => {
    const label = runLabels.get(revision.run_id);
    return label ? [label] : [];
  });
  const unnamed = payload.input_revisions.length - named.length;
  return [
    {
      label: 'Source runs',
      value:
        [...named, ...(unnamed > 0 ? [`${unnamed} more without a series`] : [])].join(', ') ||
        NO_VALUE,
    },
    { label: 'Frame', value: frames.join(', ') || NO_VALUE },
    { label: 'Units', value: units.join(', ') || NO_VALUE },
    { label: 'Quality filter', value: payload.quality_filter.join(', ') },
    {
      label: 'Points',
      value: `${payload.retained_point_count} retained of ${payload.original_point_count}, ${payload.excluded_point_count} excluded`,
    },
    {
      label: 'Process phases',
      value:
        payload.phases === null
          ? 'not captured'
          : [
              ...new Set(
                Object.values(payload.phases).flatMap((phases) =>
                  (phases as ProcessPhase[]).map(
                    (phase) => humanizeCode(phase.phase_type) || phase.phase_type
                  )
                )
              ),
            ].join(', ') || 'none recorded',
    },
  ];
}

export function seriesNotices(payload: SeriesPayload): RenderNotice[] {
  const notices: RenderNotice[] = [];
  if (payload.series.length === 0) {
    notices.push({
      code: 'no_series',
      status: blockedStatus('Empty'),
      message: 'This capture retained no series.',
    });
  }
  if (payload.excluded_point_count > 0) {
    notices.push({
      code: 'points_excluded',
      status: cautionStatus('Excluded'),
      message: `${payload.excluded_point_count} of ${payload.original_point_count} observations were excluded by the quality filter or the requested interval.`,
    });
  }
  if (payload.retained_point_count < payload.original_point_count - payload.excluded_point_count) {
    notices.push({
      code: 'reduced',
      status: neutralStatus('Reduced'),
      message: `The chart draws ${payload.retained_point_count} points reduced by ${payload.reduction_algorithm} v${payload.reduction_version}; every scientific value was computed before this reduction.`,
    });
  }
  for (const missing of payload.missing_series) {
    notices.push({
      code: `missing_series:${missing.run_id}:${missing.variable_name}`,
      status: cautionStatus('Missing series'),
      message: `${missing.variable_name} is absent for run ${missing.run_id}: ${
        MISSING_SERIES_REASONS[missing.reason]
      }.`,
    });
  }
  return notices;
}
