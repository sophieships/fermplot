import { describe, expect, it } from 'vitest';
import type { Condition } from '@/lib/validation/experiment-design.schema';
import { runConditions } from '../lib/run-conditions';

const GRAMS_PER_LITER = '00000000-0000-4000-8000-0000000000a1';
const METHANOL = '00000000-0000-4000-8000-0000000000f1';
const STRAIN = '00000000-0000-4000-8000-0000000000f2';

function assignment(
  factor: 'methanol' | 'strain',
  kind: 'planned' | 'recorded',
  value: string
): Condition {
  const numeric = factor === 'methanol';
  return {
    id: `${factor}-${kind}-${value}`,
    unit_id: '00000000-0000-4000-8000-0000000000u1',
    factor_id: numeric ? METHANOL : STRAIN,
    kind,
    value_numeric: numeric ? value : null,
    value_categorical: numeric ? null : value,
    provenance: null,
    reason: null,
    actor: 'dev',
    actor_principal_id: null,
    created_at: '2026-11-01T00:00:00Z',
    factor_version: {
      id: numeric ? `${METHANOL}-v1` : `${STRAIN}-v1`,
      version: 1,
      name: numeric ? 'Methanol setpoint' : 'Strain',
      kind: numeric ? 'numeric' : 'categorical',
      unit_id: numeric ? GRAMS_PER_LITER : null,
      dimensionless: false,
      levels: numeric ? null : ['X33', 'GS115'],
    },
  };
}

describe('runConditions', () => {
  it('labels each run with its planned levels and gives equal levels one key', () => {
    const conditions = runConditions(
      [
        {
          runId: 'a',
          assignments: [
            assignment('strain', 'planned', 'X33'),
            assignment('methanol', 'planned', '0.5'),
          ],
        },
        {
          runId: 'b',
          assignments: [
            assignment('methanol', 'planned', '0.50'),
            assignment('strain', 'planned', 'X33'),
          ],
        },
        {
          runId: 'c',
          assignments: [
            assignment('methanol', 'planned', '4'),
            assignment('strain', 'planned', 'X33'),
          ],
        },
      ],
      { [GRAMS_PER_LITER]: 'g/L' }
    );

    expect(conditions.get('a')?.label).toBe('Methanol setpoint: 0.5 g/L · Strain: X33');
    expect(conditions.get('c')?.label).toBe('Methanol setpoint: 4 g/L · Strain: X33');
    expect(conditions.get('a')?.order).toEqual([0.5, 'X33']);
    expect(conditions.get('a')?.key).toBe(conditions.get('b')?.key);
    expect(conditions.get('a')?.key).not.toBe(conditions.get('c')?.key);
  });

  it('takes the planned value over a recorded one, and a recorded one when nothing was planned', () => {
    const conditions = runConditions(
      [
        {
          runId: 'a',
          assignments: [
            assignment('methanol', 'recorded', '1.1'),
            assignment('methanol', 'planned', '1'),
          ],
        },
        { runId: 'b', assignments: [assignment('methanol', 'recorded', '2.2')] },
      ],
      { [GRAMS_PER_LITER]: 'g/L' }
    );

    expect(conditions.get('a')?.label).toBe('Methanol setpoint: 1 g/L');
    expect(conditions.get('b')?.label).toBe('Methanol setpoint: 2.2 g/L');
  });

  it('leaves out a bound run with no assignments', () => {
    expect(runConditions([{ runId: 'a', assignments: [] }], {}).has('a')).toBe(false);
  });
});
