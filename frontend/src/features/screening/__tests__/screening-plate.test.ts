import { describe, expect, it } from 'vitest';
import {
  canonicalWell,
  countWellStates,
  plateColumns,
  plateRows,
  wellAt,
} from '../lib/screening-plate';

describe('canonicalWell', () => {
  it('reads A1, a01 and A01 as one coordinate', () => {
    expect(canonicalWell('A1')).toBe('A01');
    expect(canonicalWell('a01')).toBe('A01');
    expect(canonicalWell(' A01 ')).toBe('A01');
  });

  it('returns null for anything that is not a letter and one or two digits', () => {
    expect(canonicalWell('AA1')).toBeNull();
    expect(canonicalWell('A001')).toBeNull();
    expect(canonicalWell('')).toBeNull();
  });
});

describe('plate geometry', () => {
  it.each([
    ['96', 8, 12, 'H', 'H12'],
    ['384', 16, 24, 'P', 'P24'],
  ] as const)('gives %s positions, %s rows by %s columns', (format, rows, columns, lastRow, lastWell) => {
    expect(plateRows(format)).toHaveLength(rows);
    expect(plateColumns(format)).toHaveLength(columns);
    expect(wellAt(lastRow, columns)).toBe(lastWell);
  });
});

describe('countWellStates', () => {
  it('counts every state, including the ones no cell holds', () => {
    expect(
      countWellStates([
        { state: 'planned_unexecuted' },
        { state: 'planned_unexecuted' },
        { state: 'executed_with_result' },
      ])
    ).toEqual({
      unoccupied: 0,
      planned_unexecuted: 2,
      executed_no_result: 0,
      executed_with_result: 1,
    });
  });
});
