import { describe, expect, it } from 'vitest';
import { baseSeries, baseValueAxis, gapAwareSeries, isolatedPoints } from '../chart-rules';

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
      placeholderIndices: [2],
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
      placeholderIndices: [],
    });
  });

  it('finds only readings bounded by gaps or the ends of the series', () => {
    expect(
      isolatedPoints([
        [0, 1],
        [1, null],
        [2, 2],
        [3, 3],
        [4, null],
        [5, 4],
        [6, null],
        [7, 0],
      ])
    ).toEqual([
      [0, 1],
      [5, 4],
      [7, 0],
    ]);
    expect(isolatedPoints([[0, 2]])).toEqual([[0, 2]]);
    expect(isolatedPoints([])).toEqual([]);
  });
});
