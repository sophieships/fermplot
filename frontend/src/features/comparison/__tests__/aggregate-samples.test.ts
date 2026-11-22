import { describe, expect, it } from 'vitest';
import { aggregateSamples, type CompareAggregation } from '../lib/compare-summary';

const SAMPLES = [
  { hours: 0, timeHours: 0, value: 1, quality: 'good' as const },
  { hours: 12, timeHours: 12, value: 9, quality: 'good' as const },
  { hours: 24, timeHours: 24, value: null, quality: 'good' as const },
  { hours: 36, timeHours: 36, value: 5, quality: 'good' as const },
];

describe('aggregateSamples', () => {
  it('reduces the series the way the column says', () => {
    expect(aggregateSamples(SAMPLES, { metricCode: 'titer', aggregation: 'last' })).toBe(5);
    expect(aggregateSamples(SAMPLES, { metricCode: 'titer', aggregation: 'max' })).toBe(9);
    expect(aggregateSamples(SAMPLES, { metricCode: 'titer', aggregation: 'min' })).toBe(1);
    expect(aggregateSamples(SAMPLES, { metricCode: 'titer', aggregation: 'mean' })).toBe(5);
  });

  it('skips gaps rather than counting them as zero', () => {
    expect(
      aggregateSamples(
        [
          { hours: 0, timeHours: 0, value: 4, quality: 'good' },
          { hours: 1, timeHours: 1, value: null, quality: 'good' },
        ],
        {
          metricCode: 'titer',
          aggregation: 'mean',
        }
      )
    ).toBe(4);
  });

  it('reads `at t` off the nearest recorded sample', () => {
    expect(
      aggregateSamples(SAMPLES, { metricCode: 'titer', aggregation: 'at_t', atHours: 14 })
    ).toBe(9);
  });

  it('skips bad readings in every column, nearest and extreme alike', () => {
    const flagged = [
      { hours: 0, timeHours: 0, value: 2, quality: 'good' as const },
      { hours: 10, timeHours: 10, value: 40, quality: 'bad' as const },
      { hours: 12, timeHours: 12, value: 6, quality: 'suspect' as const },
      { hours: 20, timeHours: 20, value: -30, quality: 'bad' as const },
      { hours: 24, timeHours: 24, value: 4, quality: 'good' as const },
      { hours: 30, timeHours: 30, value: 99, quality: 'bad' as const },
    ];
    const column = (aggregation: CompareAggregation, atHours?: number) =>
      aggregateSamples(flagged, { metricCode: 'titer', aggregation, atHours });

    expect(column('at_t', 10)).toBe(6);
    expect(column('max')).toBe(6);
    expect(column('min')).toBe(2);
    expect(column('mean')).toBe(4);
    expect(column('last')).toBe(4);
    expect(column('at_t', 11)).toBe(6);
  });

  it('has no answer for a series with nothing in it', () => {
    expect(aggregateSamples([], { metricCode: 'titer', aggregation: 'last' })).toBeNull();
  });
});
