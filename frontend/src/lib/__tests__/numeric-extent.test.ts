import { describe, expect, it } from 'vitest';
import { alignedNiceExtent, niceExtent, numericExtent } from '../numeric-extent';

describe('numericExtent', () => {
  it('returns the smallest and the largest, whatever order they arrive in', () => {
    expect(numericExtent([3, -1, 12, 0])).toEqual([-1, 12]);
  });

  it('has no extent for an empty list', () => {
    expect(numericExtent([])).toBeNull();
  });

  it('reads a single sample as both ends', () => {
    expect(numericExtent([7.5])).toEqual([7.5, 7.5]);
  });

  it('handles a run with 200,000 samples', () => {
    const times = Array.from({ length: 200_000 }, (_, index) => index * 0.01);

    expect(numericExtent(times)).toEqual([0, 199_999 * 0.01]);
  });
});

describe('niceExtent', () => {
  it('rounds out to whole tick steps with room above the maximum', () => {
    expect(niceExtent([0.273, 24.881])).toEqual({ min: 0, max: 30, interval: 10 });
  });

  // 1,200 RPM is a round number: without headroom it is the axis maximum and the curve
  // runs along the plot border.
  it('takes the axis past a maximum that is already a round number', () => {
    expect(niceExtent([0, 1200])).toEqual({ min: 0, max: 1500, interval: 500 });
  });

  it('keeps a narrow band narrow, on decimal steps', () => {
    expect(niceExtent([6.88, 7.05])).toEqual({ min: 6.85, max: 7.1, interval: 0.05 });
  });

  it('gives a flat series a band it is visible in', () => {
    expect(niceExtent([37, 37])).toEqual({ min: 32, max: 42, interval: 2 });
  });

  // Rounding the rough step of 26 up to 50 would draw 0–150 for a percentage that ends at 104.
  it('takes the round step nearest the rough one, so the top of the axis is not left empty', () => {
    expect(niceExtent([0, 99], 4)).toEqual({ min: 0, max: 120, interval: 20 });
  });

  it('has no extent for nothing', () => {
    expect(niceExtent(null)).toBeNull();
  });
});

describe('alignedNiceExtent', () => {
  it('fits the data into the number of steps the other axis has', () => {
    expect(alignedNiceExtent([27, 39], 2)).toEqual({ min: 20, max: 40, interval: 10 });
    expect(alignedNiceExtent([27, 39], 5)).toEqual({ min: 25, max: 50, interval: 5 });
  });
});
