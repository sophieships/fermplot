import { describe, expect, it } from 'vitest';
import { sortedJson } from '../sorted-json';

describe('sortedJson', () => {
  it('writes object keys in one order at every depth and keeps array order', () => {
    expect(sortedJson({ b: 1, a: [{ d: null, c: 'x' }, 2] })).toBe(
      '{"a":[{"c":"x","d":null},2],"b":1}'
    );
  });
});
