import type { RunSummaryEntry } from '@/lib/api/endpoints/runs';

type SummaryMetric = NonNullable<RunSummaryEntry['metrics']>[number];

export function summaryMetric(overrides: Partial<SummaryMetric> = {}): SummaryMetric {
  return {
    unit: null,
    tie_count: null,
    series_count: 1,
    unavailable_reason: null,
    excluded_observation_count: 0,
    code: 'titer',
    aggregation: 'last',
    value: null,
    ...overrides,
  };
}

export function entry(index: number, overrides: Partial<RunSummaryEntry> = {}): RunSummaryEntry {
  return {
    run_id: `run-${index}`,
    quality: { good: 100, suspect: 2, bad: 0 },
    mappings_to_review: 0,
    sparkline_series_count: 1,
    sparkline_unavailable_reason: null,
    sparkline: {
      times: [0, 1, 2, 3],
      values: [1, 4, 2, 9],
      original_point_count: 400,
    },
    metrics: [summaryMetric({ value: 14.82, unit: 'g/L' })],
    ...overrides,
  };
}
