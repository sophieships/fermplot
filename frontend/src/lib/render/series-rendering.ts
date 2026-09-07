import type { FlaggedPoint } from '@/components/charts/flagged-markers';
import type { MetricPanelEventBand } from '@/components/charts/metric-panel-option';
import { gapAwareSeries } from '@/lib/chart-rules';
import { formatMeasurementValue, NO_VALUE } from '@/lib/format-measurement';
import { humanizeCode } from '@/lib/status';
import { formatUnitSymbol } from '@/lib/units';
import type { Quality } from '@/lib/validation/common.schema';
import type { SeriesEvidence, SeriesPayload } from '@/lib/validation/artifacts.schema';
import type {
  ProcessPhase,
  RunComparisonMissingReason,
  RunEventSummary,
} from '@/lib/validation/runs.schema';
import type {
  RenderChart,
  RenderChartSeries,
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
 *  one curve over the other, so a repeated label keeps its run identity beside it. */
function seriesName(series: SeriesEvidence, members: readonly SeriesEvidence[]): string {
  const shared = members.filter((entry) => entry.run_label === series.run_label).length > 1;
  return shared ? `${series.run_label} (${series.run_id})` : series.run_label;
}

function chartSeries(
  series: SeriesEvidence,
  slot: number,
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
    slot,
    points,
    gapSpans,
    flaggedPoints: flaggedPoints(series),
  };
}

function domain(members: readonly SeriesEvidence[]): [number, number] {
  const times = members.flatMap((series) => series.times);
  if (times.length === 0) return [0, 1];
  const low = Math.min(...times);
  const high = Math.max(...times);
  return low === high ? [low, low + 1] : [low, high];
}

/** Hour zero of one run's view: its anchor for an anchored frame, its origin otherwise. */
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
        known
          ? { from: Math.min(known.from, from), to: Math.max(known.to, to) }
          : { from, to }
      );
    }
  }
  return [...spans.entries()]
    .map(([label, span]) => ({ label, ...span }))
    .sort((left, right) => left.from - right.from);
}

export function seriesCharts(payload: SeriesPayload): RenderChart[] {
  const groups = new Map<string, SeriesEvidence[]>();
  for (const series of payload.series) {
    const key = chartKey(series);
    const known = groups.get(key);
    if (known) known.push(series);
    else groups.set(key, [series]);
  }
  return [...groups.entries()].map(([key, members]) => {
    const first = members[0];
    const absolute = first.frame === 'absolute';
    return {
      key,
      metricName: first.variable_display_name,
      unit: first.unit,
      frame: first.frame,
      anchorEventType: first.anchor_event_type,
      xDomain: domain(members),
      xMode: absolute ? ('clock' as const) : ('relative' as const),
      clockOriginMs: absolute ? 0 : null,
      series: members.map((series, slot) => chartSeries(series, slot, members)),
      eventBands: eventBands(payload, members),
      phaseBands: phaseBands(payload, members),
      qualityFilter: [...payload.quality_filter],
    };
  });
}

const TIMESTAMP_FORMAT_FIELDS = {
  year: 'numeric',
  month: 'short',
  day: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hour12: false,
  timeZoneName: 'short',
} as const;

function originLabel(origin: SeriesEvidence['observation_origins'][number]): string {
  if (origin.kind === 'source_cell') {
    return `${origin.column_name} row ${origin.row_index} of source ${origin.data_source_id}`;
  }
  if (origin.kind === 'assay_result') return `Assay sample ${origin.sample_id}`;
  return `Manual entry ${origin.entry_id}`;
}

/** Every retained point of one chart, with the stored number beside its presentation. */
export function retainedPointTable(
  payload: SeriesPayload,
  chart: RenderChart,
  options: RenderOptions
): RenderTable {
  const unit = formatUnitSymbol(chart.unit);
  const timestampFormat = new Intl.DateTimeFormat(options.locale, {
    ...TIMESTAMP_FORMAT_FIELDS,
    timeZone: options.timeZone,
  });
  const members = payload.series.filter((series) => chartKey(series) === chart.key);
  const rows = members.flatMap((series) =>
    series.times.map((time, index) => {
      const value = series.values[index];
      const quality: Quality = series.qualities[index];
      const timestamp = series.timestamps[index];
      return {
        key: `${series.series_id}:${index}`,
        cells: [
          {
            text: series.run_label,
            value: null,
            detail: `${series.run_id} · ${series.series_id}`,
            status: null,
          },
          { text: time.toFixed(3), value: time, detail: null, status: null },
          {
            text: timestamp === null ? NO_VALUE : timestampFormat.format(new Date(timestamp)),
            value: null,
            detail: timestamp,
            status: null,
          },
          { text: formatMeasurementValue(value), value, detail: null, status: null },
          { text: '', value: null, detail: null, status: qualityStatus(quality) },
          {
            text: series.gap_after[index] ? 'Gap follows' : '',
            value: null,
            detail: null,
            status: series.gap_after[index]
              ? cautionStatus('Gap', 'The next reading is not continuous with this one')
              : null,
          },
          {
            text: originLabel(series.observation_origins[index]),
            value: null,
            detail: null,
            status: null,
          },
        ],
      };
    })
  );
  return {
    caption: `Retained points: ${chart.metricName}${unit ? ` (${unit})` : ''}`,
    columns: [
      { key: 'run', label: 'Run', unit: null, numeric: false },
      {
        key: 'time',
        label: chart.xMode === 'clock' ? 'Hours since epoch' : 'Elapsed hours',
        unit: 'h',
        numeric: true,
      },
      { key: 'timestamp', label: 'Timestamp', unit: null, numeric: false },
      { key: 'value', label: chart.metricName, unit, numeric: true },
      { key: 'quality', label: 'Quality', unit: null, numeric: false },
      { key: 'gap', label: 'Gap', unit: null, numeric: false },
      { key: 'origin', label: 'Observation origin', unit: null, numeric: false },
    ],
    rows,
  };
}

export function seriesFacts(payload: SeriesPayload): RenderFact[] {
  const frames = [...new Set(payload.series.map((series) => series.frame))];
  const units = [
    ...new Set(payload.series.map((series) => formatUnitSymbol(series.unit) ?? 'none')),
  ];
  return [
    { label: 'Series representation', value: payload.series_representation },
    { label: 'Frame', value: frames.join(', ') || NO_VALUE },
    { label: 'Units', value: units.join(', ') || NO_VALUE },
    { label: 'Quality filter', value: payload.quality_filter.join(', ') },
    {
      label: 'Reduction',
      value: `${payload.reduction_algorithm} v${payload.reduction_version}, budget ${payload.point_budget} points per series`,
    },
    {
      label: 'Points',
      value: `${payload.retained_point_count} retained of ${payload.original_point_count}, ${payload.excluded_point_count} excluded`,
    },
    { label: 'Series discovered', value: String(payload.discovered_series) },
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
    {
      label: 'Sources',
      value:
        payload.sources
          .map((source) => `${source.data_source_id}@${source.sha256}`)
          .join(', ') || 'none pinned; every retained point was entered by hand',
    },
    {
      label: 'Catalogue',
      value: `epoch ${payload.catalogue_epoch}, fingerprint ${payload.catalog_fingerprint}`,
    },
    {
      label: 'Consumed run revisions',
      value: payload.input_revisions
        .map((revision) => `${revision.run_id}@${revision.data_revision}`)
        .join(', '),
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
