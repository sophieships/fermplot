import { describe, expect, it } from 'vitest';
import { baseSeries, baseValueAxis, gapAwareSeries } from '../chart-rules';

describe('chart rules', () => {
  it('hands out a new object each call', () => {
    expect(baseValueAxis()).not.toBe(baseValueAxis());
    expect(baseSeries()).not.toBe(baseSeries());
  });

  it('turns a server-marked hole into a null point and a gap span', () => {
    expect(
      gapAwareSeries(
        [
          [0, 1],
          [1, 2],
          [7, 3],
          [8, 4],
        ],
        [false, true, false, false]
      )
    ).toEqual({
      points: [
        [0, 1],
        [1, 2],
        [7, null],
        [7, 3],
        [8, 4],
      ],
      gapSpans: [{ from: 1, to: 7 }],
    });
  });

  it('adds no chart artifact to a continuous irregular series', () => {
    const points: [number, number][] = [
      [0, 1],
      [1, 2],
      [3, 3],
      [6, 4],
    ];

    expect(gapAwareSeries(points, [false, false, false, false])).toEqual({
      points,
      gapSpans: [],
    });
  });
});
