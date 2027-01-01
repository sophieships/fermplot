import type { MetricPanelAssayPoint } from '@/components/charts/metric-panel-option';
import type { RunAssayResult } from '@/lib/api/endpoints/runs';
import type { SampleRead } from '@/lib/api/endpoints/samples';
import { sampleElapsedHours } from '@/lib/sample-elapsed-hours';
import { assayPlotKey, type SeriesDescriptor, seriesClockOriginMs } from '@/lib/series-identity';
import { metricNameWithoutUnit } from '@/lib/units';
import type { ObservationOrigin } from '@/lib/validation/series.schema';

export interface AssaySeriesPoint extends MetricPanelAssayPoint {
  observationOrigin: ObservationOrigin;
  resultId: string;
  acquisitionId: string;
}

/** One plotted marker group: an imported acquisition, or a run's manual entries of one analyte. */
export interface AssaySeries {
  key: string;
  /** The first member's descriptor; `descriptors` lists every member acquisition's. */
  descriptor: SeriesDescriptor;
  descriptors: SeriesDescriptor[];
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
  results: readonly RunAssayResult[],
  samples: readonly SampleRead[]
): AssayOverlay {
  const groups = new Map<string, AssaySeries>();
  const excluded = new Map<string, AssayOverlayExclusion>();
  const timesByOrigin = new Map<number | null, Map<string, number>>();
  const sampleNames = new Map(
    samples.map((sample) => [sample.id, sample.sample_name || sample.sample_code])
  );
  function exclude(result: RunAssayResult, reason: AssayExclusionReason) {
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
    if (!result.display_only_reason && result.canonical_status === 'unconvertible') {
      exclude(result, 'unconvertible');
      continue;
    }
    const value = result.display_only_reason
      ? result.value_numeric
      : result.canonical_value_numeric;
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
    const key = assayPlotKey(result.descriptor) + (result.display_only_reason ?? '');
    const group = groups.get(key) ?? {
      key,
      descriptor: result.descriptor,
      descriptors: [],
      metricCode: result.metric_code,
      metricName:
        metricNameWithoutUnit(result.metric_display_name, result.descriptor.unit_symbol) +
        (result.display_only_reason ? ' · As reported' : ''),
      unit: result.descriptor.unit_symbol,
      points: [],
    };
    if (!group.descriptors.some((entry) => entry.acquisition.id === result.acquisition_id))
      group.descriptors.push(result.descriptor);
    group.points.push({
      hours,
      value,
      unit: group.unit,
      quality: result.quality,
      ...(result.censoring ? { censoring: result.censoring } : {}),
      ...(result.value_numeric == null
        ? {}
        : { reported: { value: result.value_numeric, unit: result.unit_symbol ?? null } }),
      observation: observationLabel(sampleNames.get(result.sample_id), result.descriptor),
      observationOrigin: result.observation_origin,
      resultId: result.id,
      acquisitionId: result.descriptor.acquisition.id,
    });
    groups.set(key, group);
  }
  for (const group of groups.values()) group.points.sort((left, right) => left.hours - right.hours);
  return { series: [...groups.values()], excluded: [...excluded.values()] };
}

/** Manual entries of one analyte share a marker group across methods, so their label names the method. */
function observationLabel(
  sample: string | undefined,
  descriptor: SeriesDescriptor
): string | undefined {
  const method =
    descriptor.acquisition.native_origin.kind === 'manual_entry' ? descriptor.method : null;
  return [sample, method].filter(Boolean).join(' · ') || undefined;
}
