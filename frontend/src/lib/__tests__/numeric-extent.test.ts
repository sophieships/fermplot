import { describe, expect, it } from 'vitest';
import { formatTickValue } from '../format-measurement';
import {
  alignedNiceExtent,
  axisTicks,
  type NiceAxisExtent,
  niceExtent,
  numericExtent,
} from '../numeric-extent';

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

  it('ends on whole steps, without the noise that adding steps to the minimum leaves', () => {
    expect(alignedNiceExtent([-2.449e-8, -1.135788e-8], 6)).toEqual({
      min: -2.5e-8,
      max: 5e-9,
      interval: 5e-9,
    });
  });

  it('spans zero on the steps of an axis whose values nearly coincide', () => {
    const narrow = niceExtent([1.000000000005, 1.00000000000501], 4);
    const intervals = axisTicks(narrow!).length - 1;

    expect(intervals).toBe(2);
    expect(alignedNiceExtent([-1, 1], intervals)).toEqual({ min: -2, max: 2, interval: 2 });
  });

  // One round step holds only one sign, so no width of it ever covers these.
  it('returns equal steps over the data when no round step fits', () => {
    expect(alignedNiceExtent([-1, 1], 1)).toEqual({ min: -1, max: 1.1, interval: 2.1 });
  });
});

describe('extents at the ends of the number range', () => {
  const { MAX_VALUE, MIN_VALUE } = Number;
  const extents: [number, number][] = [
    [0, 0],
    [0, MIN_VALUE],
    [MIN_VALUE, MIN_VALUE],
    [-MIN_VALUE, MIN_VALUE],
    [-1e-322, 3e-322],
    [1e-310, 1.0000000000001e-310],
    [0, MAX_VALUE],
    [MAX_VALUE, MAX_VALUE],
    [-MAX_VALUE, -MAX_VALUE],
    [-1e308, 5e307],
    [-1e308, 7.9e307],
    [-MAX_VALUE / 2, MAX_VALUE / 2],
  ];

  function expectReadable(axis: NiceAxisExtent | null, [low, high]: [number, number]) {
    const { min, max, interval } = axis!;
    const ticks = axisTicks(axis!);
    expect([min, max, max - min, interval, ...ticks].every(Number.isFinite)).toBe(true);
    // A chart also needs its pixels per unit to be a number.
    expect(4000 / (max - min)).toBeLessThan(Number.POSITIVE_INFINITY);
    expect(min).toBeLessThanOrEqual(low);
    expect(max).toBeGreaterThanOrEqual(high);
    expect(ticks.length).toBeGreaterThanOrEqual(3);
    expect([ticks[0], ticks.at(-1)]).toEqual([min, max]);
    expect(ticks.every((tick, index) => index === 0 || tick > ticks[index - 1])).toBe(true);
    expect(new Set(ticks.map((value) => formatTickValue(value, interval))).size).toBe(ticks.length);
    return ticks;
  }

  it.each([
    [-1e308, 1e308],
    [-MAX_VALUE, MAX_VALUE],
  ])('has no axis for %s to %s, whose span is past the largest number', (low, high) => {
    expect(niceExtent([low, high])).toBeNull();
    expect(alignedNiceExtent([low, high], 4)).toBeNull();
  });

  it.each(extents)('covers %s to %s with finite, distinct ticks', (low, high) => {
    expectReadable(niceExtent([low, high], 4), [low, high]);
    for (const intervals of [2, 3, 4, 5, 6]) {
      const ticks = expectReadable(alignedNiceExtent([low, high], intervals), [low, high]);
      expect(ticks).toHaveLength(intervals + 1);
    }
  });
});
