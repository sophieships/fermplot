import { describe, expect, it } from 'vitest';
import { numericExtent } from '../numeric-extent';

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

  it('survives a run with more samples than a spread can carry', () => {
    const times = Array.from({ length: 200_000 }, (_, index) => index * 0.01);

    expect(() => Math.min(...times)).toThrow(RangeError);
    expect(numericExtent(times)).toEqual([0, 199_999 * 0.01]);
  });
});
