import { expect, it } from 'vitest';
import { ConditionDecimalSchema } from '@/lib/validation/experiment-design.schema';

it('retains exact decimal strings and rejects non-finite or excessive precision', () => {
  expect(ConditionDecimalSchema.parse('9007199254740993.123456789012345678')).toBe(
    '9007199254740993.123456789012345678'
  );
  for (const value of ['NaN', 'Infinity', '1e100', '0.0000000000000000001'])
    expect(ConditionDecimalSchema.safeParse(value).success).toBe(false);
});
