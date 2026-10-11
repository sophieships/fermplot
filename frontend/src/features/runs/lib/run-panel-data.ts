import type { MetricPanelSpec } from '../components/metric-panel-grid';
import { temporalToleranceHours } from '@/lib/temporal-nearest';
import {
  descriptorIdentity,
  seriesClockOriginMs,
  seriesCoordinateKey,
  seriesCoordinateLabel,
} from '@/lib/series-identity';
import type { ObservationOrigin, SeriesDescriptor } from '@/lib/validation/series.schema';
import type {
  MetricPanelAssayPoint,
  MetricPanelFlaggedPoint,
  MetricPanelPhaseBand,
} from '@/components/charts/metric-panel-option';
import { numericExtent } from '@/lib/numeric-extent';
import { gapAwareSeries, type GapAwareSeries } from '@/lib/chart-rules';
import { MS_PER_HOUR, sampleElapsedHours } from '@/lib/sample-elapsed-hours';
import { formatUnitSymbol } from '@/lib/units';
import type { MeasurementCategory } from '@/lib/validation/metrics.schema';
import type { ProcessPhase, RunDataResponse, RunDataVariable } from '@/lib/validation/runs.schema';
import type { AssayResultRead, SampleRead } from '@/lib/validation/samples.schema';
import { metricNameWithoutUnit, type PlottableMetric } from './plottable-metrics';

export interface MetricCategoryEntry {
  code: string;
  measurement_category?: MeasurementCategory | null;
}

export function plottableMetrics(
  variables: readonly RunDataVariable[],
  catalog: readonly MetricCategoryEntry[] | undefined,
  assays: readonly AssayResultRead[] = []
): PlottableMetric[] {
  const categoryByCode = new Map(
    (catalog ?? []).map((metric) => [metric.code, metric.measurement_category ?? null])
  );
  const choices = [
    ...variables.map((variable) => ({
      code: variable.variable_name,
      name: metricNameWithoutUnit(variable.variable_display_name, variable.unit ?? null),
      unit: variable.unit ?? null,
      category: categoryByCode.get(variable.variable_name) ?? null,
    })),
    ...assays
      .filter((result) => result.descriptor !== null)
      .map((result) => ({
        code: result.metric_code,
        name: metricNameWithoutUnit(result.metric_display_name, result.descriptor!.unit_symbol),
        unit: result.descriptor!.unit_symbol,
        category: categoryByCode.get(result.metric_code) ?? null,
      })),
  ];
  return [...new Map(choices.map((choice) => [choice.code, choice])).values()];
}

export function sharedXDomain(data: RunDataResponse): [number, number] | null {
  const times =
    data.unified_time.length > 0
      ? data.unified_time
      : data.variables.flatMap((variable) => variable.times);
  return numericExtent(times);
}

export interface AssaySeriesPoint extends MetricPanelAssayPoint {
  observationOrigin: ObservationOrigin;
  resultId: string;
}

export interface AssaySeries {
  key: string;
  descriptor: SeriesDescriptor;
  metricCode: string;
  metricName: string;
  unit: string | null;
  points: AssaySeriesPoint[];
}

export type AssayExclusionReason =
  | 'unconvertible'
  | 'identity_unresolved'
  | 'no_numeric_value'
  | 'no_sample_time';
export interface AssayOverlayExclusion {
  metricCode: string;
  reason: AssayExclusionReason;
  count: number;
  unitSymbols: string[];
}
export interface AssayOverlay {
  series: AssaySeries[];
  excluded: AssayOverlayExclusion[];
}

export function assaySeriesForSnapshot(
  results: readonly AssayResultRead[],
  samples: readonly SampleRead[]
): AssayOverlay {
  const groups = new Map<string, AssaySeries>();
  const excluded = new Map<string, AssayOverlayExclusion>();
  const timesByOrigin = new Map<number | null, Map<string, number>>();
  function exclude(result: AssayResultRead, reason: AssayExclusionReason) {
    const key = JSON.stringify([result.metric_code, reason]);
    const entry = excluded.get(key) ?? {
      metricCode: result.metric_code,
      reason,
      count: 0,
      unitSymbols: [],
    };
    entry.count += 1;
    if (result.unit_symbol && !entry.unitSymbols.includes(result.unit_symbol))
      entry.unitSymbols.push(result.unit_symbol);
    excluded.set(key, entry);
  }
  for (const result of results) {
    if (
      !result.descriptor ||
      !result.observation_origin ||
      result.acquisition_id !== result.descriptor.acquisition.id
    ) {
      exclude(result, 'identity_unresolved');
      continue;
    }
    if (result.canonical_status === 'unconvertible') {
      exclude(result, 'unconvertible');
      continue;
    }
    const value =
      result.canonical_status === 'converted'
        ? result.canonical_value_numeric
        : result.value_numeric;
    if (value == null || !Number.isFinite(value)) {
      exclude(result, 'no_numeric_value');
      continue;
    }
    const origin = seriesClockOriginMs(result.descriptor);
    let times = timesByOrigin.get(origin);
    if (!times) {
      times = sampleElapsedHours(samples, origin);
      timesByOrigin.set(origin, times);
    }
    const hours = times.get(result.sample_id);
    if (hours == null) {
      exclude(result, 'no_sample_time');
      continue;
    }
    const key = descriptorIdentity(result.descriptor);
    const group = groups.get(key) ?? {
      key: `assay:${key}`,
      descriptor: result.descriptor,
      metricCode: result.metric_code,
      metricName: metricNameWithoutUnit(result.metric_display_name, result.descriptor.unit_symbol),
      unit: result.descriptor.unit_symbol,
      points: [],
    };
    group.points.push({
      hours,
      value,
      unit: group.unit,
      quality: result.quality,
      ...(result.value_numeric == null
        ? {}
        : { reported: { value: result.value_numeric, unit: result.unit_symbol ?? null } }),
      observationOrigin: result.observation_origin,
      resultId: result.id,
    });
    groups.set(key, group);
  }
  for (const group of groups.values()) group.points.sort((left, right) => left.hours - right.hours);
  return { series: [...groups.values()], excluded: [...excluded.values()] };
}

export function variablePoints(variable: RunDataVariable): [number, number | null][] {
  return variable.times.map((time, index) => [time, variable.values[index] ?? null]);
}

/** Plottable points whose stored quality is not `good`, each carrying that quality. */
export function variableFlaggedPoints(variable: RunDataVariable): MetricPanelFlaggedPoint[] {
  const flagged: MetricPanelFlaggedPoint[] = [];
  variable.times.forEach((hours, index) => {
    const value = variable.values[index];
    const quality = variable.qualities[index];
    if (value != null && quality !== 'good') flagged.push({ hours, value, quality });
  });
  return flagged;
}

export function variableChartSeries(variable: RunDataVariable): GapAwareSeries {
  return gapAwareSeries(variablePoints(variable), variable.gap_after);
}

export function panelFootnote(variable: RunDataVariable | undefined, assayCount: number): string {
  if (!variable || variable.times.length === 0) {
    return `showing ${assayCount.toLocaleString()} assay points · offline, no downsampling`;
  }
  const shown = variable.times.length;
  if (variable.downsampled) {
    const original = variable.original_point_count ?? shown;
    return `showing ${shown.toLocaleString()} of ${original.toLocaleString()} points · extrema preserved`;
  }
  return `showing ${shown.toLocaleString()} points`;
}

export function formatHourRange([from, to]: readonly [number, number]): string {
  return `${Math.round(from)}–${Math.round(to)} h`;
}

export interface OverlayAxisGroup {
  axes: RunDataVariable[][];
  leftBehind: RunDataVariable[];
}

export function overlayAxisGroup(variables: readonly RunDataVariable[]): OverlayAxisGroup {
  const byUnit = new Map<string, RunDataVariable[]>();
  for (const variable of variables) {
    const key = formatUnitSymbol(variable.unit) ?? '';
    byUnit.set(key, [...(byUnit.get(key) ?? []), variable]);
  }
  const units = [...byUnit.keys()].slice(0, 2);
  const axes = units.map((unit) => byUnit.get(unit) ?? []);
  const taken = new Set(axes.flat());
  return { axes, leftBehind: variables.filter((variable) => !taken.has(variable)) };
}

export const BANDED_PHASE_TYPE = 'production';

function phaseHours(
  hours: number | null | undefined,
  timestamp: string | null | undefined,
  originMs: number | null
): number | null {
  if (hours != null && Number.isFinite(hours)) return hours;
  if (!timestamp || originMs === null) return null;
  const at = Date.parse(timestamp);
  return Number.isFinite(at) ? (at - originMs) / MS_PER_HOUR : null;
}

// A phase anchored only by wall clock is converted against the run's origin and dropped when
// there is none.
export function productionBand(
  phases: readonly ProcessPhase[] | undefined,
  originMs: number | null
): MetricPanelPhaseBand | null {
  const phase = phases?.find((entry) => entry.phase_type === BANDED_PHASE_TYPE);
  if (!phase) return null;
  const from = phaseHours(phase.start_time_hours, phase.start_ts_utc, originMs);
  const to = phaseHours(phase.end_time_hours, phase.end_ts_utc, originMs);
  if (from === null || to === null || to <= from) return null;
  return { from, to };
}

/**
 * What tells two acquisitions of one metric apart in a panel title (#819). Recorded labels
 * (instrument, channel, replicate) come first, but ingestion rarely records any, so the
 * source kind separates an assay from an online series and unlabelled acquisitions of one
 * kind are numbered in plot order. The acquisition id stays in the title tooltip only.
 */
export function acquisitionTitleSuffixes(
  acquisitions: readonly SeriesDescriptor['acquisition'][]
): string[] {
  const kinds = new Set(acquisitions.map((acquisition) => acquisition.source_kind));
  const bases = acquisitions.map((acquisition) =>
    [
      acquisition.instrument_label,
      acquisition.channel_label,
      acquisition.technical_replicate_label,
      kinds.size > 1 ? (acquisition.source_kind === 'assay' ? 'assay' : 'online') : null,
    ]
      .filter(Boolean)
      .join(' · ')
  );
  const shared = new Map<string, number>();
  for (const base of bases) shared.set(base, (shared.get(base) ?? 0) + 1);
  const ordinals = new Map<string, number>();
  return bases.map((base) => {
    if ((shared.get(base) ?? 0) < 2) return base;
    const ordinal = (ordinals.get(base) ?? 0) + 1;
    ordinals.set(base, ordinal);
    return base ? `${base} ${ordinal}` : `acquisition ${ordinal}`;
  });
}

/**
 * The `acquisitionTitleSuffixes` suffix for each entry whose metric has more than one
 * acquisition among the entries, and an empty string for the rest.
 */
export function acquisitionNameSuffixes(
  entries: readonly { metricCode: string; descriptor: SeriesDescriptor }[]
): string[] {
  const byMetric = new Map<string, number[]>();
  entries.forEach((entry, index) =>
    byMetric.set(entry.metricCode, [...(byMetric.get(entry.metricCode) ?? []), index])
  );
  const suffixes = entries.map(() => '');
  for (const indexes of byMetric.values()) {
    const acquisitions = new Map(
      indexes.map((index) => {
        const acquisition = entries[index].descriptor.acquisition;
        return [acquisition.id, acquisition] as const;
      })
    );
    if (acquisitions.size < 2) continue;
    const titles = acquisitionTitleSuffixes([...acquisitions.values()]);
    const byId = new Map([...acquisitions.keys()].map((id, position) => [id, titles[position]]));
    for (const index of indexes)
      suffixes[index] = byId.get(entries[index].descriptor.acquisition.id) ?? '';
  }
  return suffixes;
}

export function withSuffix(name: string, suffix: string): string {
  return suffix ? `${name} · ${suffix}` : name;
}

export function buildRunMetricPanels(
  data: RunDataResponse,
  selectedCodes: readonly string[],
  assays: AssayOverlay,
  maxPoints: number
): MetricPanelSpec[] {
  return selectedCodes.flatMap((code) => {
    const variables = data.variables.filter((variable) => variable.variable_name === code);
    const panels: MetricPanelSpec[] = variables.map((variable) => {
      const chart = variableChartSeries(variable);
      const offline = variable.descriptor.acquisition.source_kind === 'assay';
      return {
        code: variable.series_id,
        metricCode: code,
        descriptor: variable.descriptor,
        observationOrigins: variable.observation_origins,
        name: metricNameWithoutUnit(variable.variable_display_name, variable.unit ?? null),
        unit: variable.descriptor.unit_symbol,
        points: variablePoints(variable),
        qualities: [...variable.qualities],
        chartPoints: offline ? [] : chart.points,
        gapSpans: offline ? [] : chart.gapSpans,
        assayPoints: offline
          ? variable.times.flatMap((hours, index) => {
              const value = variable.values[index];
              return value === null
                ? []
                : [
                    {
                      hours,
                      value,
                      quality: variable.qualities[index],
                      unit: variable.descriptor.unit_symbol,
                    },
                  ];
            })
          : [],
        flaggedPoints: offline ? [] : variableFlaggedPoints(variable),
        toleranceHours: temporalToleranceHours({
          medianIntervalHours: variable.median_interval_hours,
          downsampled: variable.downsampled ?? false,
          hours: variable.times,
          maxPoints,
        }),
        footnote: panelFootnote(variable, 0),
      };
    });
    for (const series of assays.series.filter((entry) => entry.metricCode === code)) {
      panels.push({
        code: series.key,
        metricCode: code,
        descriptor: series.descriptor,
        observationOrigins: series.points.map((point) => point.observationOrigin),
        name: series.metricName,
        unit: series.unit,
        points: [],
        qualities: [],
        chartPoints: [],
        gapSpans: [],
        assayPoints: series.points,
        flaggedPoints: [],
        toleranceHours: 0,
        footnote: `${series.points.length.toLocaleString()} independent assay observations · no downsampling`,
      });
    }
    const suffixes = acquisitionNameSuffixes(panels);
    for (const [index, panel] of panels.entries())
      panel.name = withSuffix(panel.name, suffixes[index]);
    return panels;
  });
}

export interface RunPanelGroup {
  key: string;
  label: string;
  descriptor: SeriesDescriptor;
  panels: MetricPanelSpec[];
  domain: [number, number] | null;
}
export function runPanelGroups(panels: readonly MetricPanelSpec[]): RunPanelGroup[] {
  const groups = new Map<string, MetricPanelSpec[]>();
  for (const panel of panels) {
    const key = seriesCoordinateKey(panel.descriptor);
    groups.set(key, [...(groups.get(key) ?? []), panel]);
  }
  return [...groups].map(([key, members]) => ({
    key,
    label: seriesCoordinateLabel(members[0].descriptor),
    descriptor: members[0].descriptor,
    panels: members,
    domain: numericExtent(
      members.flatMap((panel) => [
        ...panel.points.map(([hours]) => hours),
        ...panel.assayPoints.map((point) => point.hours),
      ])
    ),
  }));
}
