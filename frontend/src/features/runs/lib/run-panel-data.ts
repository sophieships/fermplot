import type { MetricPanelSpec } from '../components/metric-panel-grid';
import { formatCount } from '@/lib/format-number';
import { temporalToleranceHours } from '@/lib/temporal-nearest';
import type { AssayOverlay } from '@/lib/assay-overlay';
import {
  acquisitionNameSuffixes,
  seriesCoordinateKey,
  seriesCoordinateLabel,
  withSuffix,
} from '@/lib/series-identity';
import type { components } from '@/lib/api/generated/openapi';
import type {
  MetricPanelFlaggedPoint,
  MetricPanelPhaseBand,
} from '@/components/charts/metric-panel-option';
import { pluralize } from '@/lib/count-label';
import { numericExtent } from '@/lib/numeric-extent';
import { gapAwareSeries, type GapAwareSeries } from '@/lib/chart-rules';
import { MS_PER_HOUR } from '@/lib/sample-elapsed-hours';
import { formatUnitSymbol, metricNameWithoutUnit } from '@/lib/units';
import type { MeasurementCategory } from '@/lib/validation/metrics.schema';
import type {
  ProcessPhase,
  RunAssayResult,
  RunDataResponse,
  RunDataVariable,
} from '@/lib/api/endpoints/runs';
import type { PlottableMetric } from './plottable-metrics';

type SeriesDescriptor = components['schemas']['SeriesDescriptor'];

export interface MetricCategoryEntry {
  code: string;
  measurement_category?: MeasurementCategory | null;
}

export function plottableMetrics(
  variables: readonly RunDataVariable[],
  catalog: readonly MetricCategoryEntry[] | undefined,
  assays: readonly RunAssayResult[] = []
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
    return `showing ${formatCount(assayCount)} assay ${pluralize(assayCount, 'point')} · offline, no downsampling`;
  }
  const shown = variable.times.length;
  if (variable.downsampled) {
    const original = variable.original_point_count ?? shown;
    return `showing ${formatCount(shown)} of ${formatCount(original)} points · extrema preserved`;
  }
  return `showing ${formatCount(shown)} ${pluralize(shown, 'point')}`;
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
        descriptors: [variable.descriptor],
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
        descriptors: series.descriptors,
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
        footnote: `${formatCount(series.points.length)} independent assay ${pluralize(series.points.length, 'observation')} · no downsampling`,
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
