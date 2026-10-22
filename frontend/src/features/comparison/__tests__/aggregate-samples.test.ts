import { describe, expect, it } from 'vitest';
import { aggregateSamples } from '../lib/compare-summary';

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

  it('has no answer for a series with nothing in it', () => {
    expect(aggregateSamples([], { metricCode: 'titer', aggregation: 'last' })).toBeNull();
  });
});
