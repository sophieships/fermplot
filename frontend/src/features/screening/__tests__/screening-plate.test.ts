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
  it('gives 96 positions as A–H by 1–12', () => {
    expect(plateRows('96')).toHaveLength(8);
    expect(plateColumns('96')).toHaveLength(12);
    expect(wellAt('H', 12)).toBe('H12');
  });

  it('gives 384 positions as A–P by 1–24', () => {
    expect(plateRows('384')).toHaveLength(16);
    expect(plateColumns('384')).toHaveLength(24);
    expect(wellAt('P', 24)).toBe('P24');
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
