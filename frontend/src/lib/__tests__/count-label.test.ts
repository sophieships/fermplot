import { describe, expect, it } from 'vitest';
import { countLabel } from '../count-label';

describe('countLabel', () => {
  it.each([
    [1, '1 run'],
    [0, '0 runs'],
    [1234, '1,234 runs'],
  ])('labels %p as %s', (count, expected) => {
    expect(countLabel(count, 'run')).toBe(expected);
  });
});
