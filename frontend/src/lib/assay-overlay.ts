import type { MetricPanelAssayPoint } from '@/components/charts/metric-panel-option';
import { sampleElapsedHours } from '@/lib/sample-elapsed-hours';
import { descriptorIdentity, seriesClockOriginMs } from '@/lib/series-identity';
import { metricNameWithoutUnit } from '@/lib/units';
import type { ObservationOrigin, SeriesDescriptor } from '@/lib/validation/series.schema';
import type { AssayResultRead, SampleRead } from '@/lib/validation/samples.schema';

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
