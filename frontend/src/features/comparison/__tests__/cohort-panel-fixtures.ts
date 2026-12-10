import {
  FIXTURE_ACQUISITION_ID,
  fixtureDescriptor,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';
import type { CohortSample } from '../lib/compare-assay-series';
import type { CohortPanel } from '../lib/compare-cohort';

export function cohortSample(overrides: Partial<CohortSample> = {}): CohortSample {
  return {
    observationOrigin: fixtureOrigin(),
    timestampUtc: null,
    hours: 0,
    timeHours: 0,
    sourceTimeHours: 0,
    value: 1,
    quality: 'good',
    gapAfter: false,
    ...overrides,
  };
}

/** A panel holding one series for run A with the given samples. */
export function runAPanel(
  metric: { code: string; name: string; unit: string },
  samples: CohortSample[],
  yDomain: [number, number]
): CohortPanel {
  return {
    metricCode: metric.code,
    coordinateKey: 'run_relative',
    coordinateLabel: 'Hours from the persisted run origin',
    canUseRunAnnotations: true,
    code: metric.code,
    name: metric.name,
    unit: metric.unit,
    series: [
      {
        seriesId: metric.code,
        acquisitionId: FIXTURE_ACQUISITION_ID,
        descriptor: fixtureDescriptor('run-a'),
        seriesName: 'run_a',
        runId: 'run-a',
        runName: 'run_a',
        slot: 0,
        dash: 0,
        condition: null,
        samples,
        points: samples.map((sample) => [sample.hours, sample.value]),
        gapSpans: [],
        assayPoints: [],
        flaggedPoints: [],
        unit: metric.unit,
        pointCount: samples.length,
        originalPointCount: samples.length,
        downsampled: false,
        summary: null,
        toleranceHours: 3,
      },
    ],
    excluded: [],
    converted: [],
    yDomain,
    offline: false,
  };
}
