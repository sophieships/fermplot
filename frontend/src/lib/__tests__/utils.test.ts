import { describe, expect, it } from 'vitest';
import { cn } from '../utils';

describe('cn', () => {
  it.each([
    ['text-mono text-muted-foreground', 'text-mono text-muted-foreground'],
    ['text-sm text-mono', 'text-mono'],
    ['shadow-hairline-bottom shadow-border', 'shadow-hairline-bottom shadow-border'],
    ['shadow-sm shadow-hairline-right', 'shadow-hairline-right'],
  ])('merges %s to %s', (input, expected) => {
    expect(cn(input)).toBe(expected);
  });
});
