import type {
  RunComparisonAssaySeries,
  RunComparisonResponse,
  RunComparisonSeries,
} from '@/lib/api/endpoints/runs';
import { MS_PER_HOUR } from '@/lib/sample-elapsed-hours';
import type { Quality } from '@/lib/validation/common.schema';
import type { ObservationOrigin } from '@/lib/validation/series.schema';

export interface CohortSample {
  sampleId?: string;
  sampleCode?: string;
  sampleName?: string | null;
  observationOrigin: ObservationOrigin;
  timestampUtc: string | null;
  sourceTimeHours: number | null;
  hours: number;
  timeHours: number | null;
  value: number | null;
  quality: Quality;
  gapAfter: boolean;
}

type ComparisonPlotSeries = RunComparisonSeries | RunComparisonAssaySeries;

export function comparisonPlotSeries(
  comparison: Pick<RunComparisonResponse, 'series' | 'assay_series'>
): ComparisonPlotSeries[] {
  return [...comparison.series, ...(comparison.assay_series ?? [])];
}

/**
 * Hours since the Unix epoch. Clock mode keeps the hours value axis and moves the origin
 * to the epoch; a zero `clockOriginMs` lets the axis label those hours as dates.
 */
function clockHours(timestamp: string | null | undefined): number | null {
  if (!timestamp) return null;
  const at = Date.parse(timestamp);
  return Number.isFinite(at) ? at / MS_PER_HOUR : null;
}

export function comparisonSeriesSamples(
  series: ComparisonPlotSeries,
  mode: 'relative' | 'clock'
): CohortSample[] {
  const assay = 'sample_ids' in series ? series : null;
  const samples: CohortSample[] = [];
  for (const [index, timeHours] of series.times.entries()) {
    const timestamp = series.timestamps[index];
    const hours = mode === 'clock' ? clockHours(timestamp) : timeHours;
    if (hours === null || !Number.isFinite(hours)) continue;
    samples.push({
      ...(assay && {
        sampleId: assay.sample_ids[index],
        sampleCode: assay.sample_codes[index],
        sampleName: assay.sample_names[index],
      }),
      observationOrigin: series.observation_origins[index],
      timestampUtc: timestamp,
      sourceTimeHours: series.source_time_hours[index],
      hours,
      timeHours,
      value: series.values[index],
      quality: series.qualities[index],
      gapAfter: 'gap_after' in series && series.gap_after[index],
    });
  }
  return samples;
}

export function cohortSampleLabel(
  sample: Partial<Pick<CohortSample, 'sampleName' | 'sampleCode'>>
): string | undefined {
  return sample.sampleName || sample.sampleCode || undefined;
}
