import { describe, expect, it } from 'vitest';
import { APIError, isAccessRefusal, ValidationError } from '../errors';

describe('Error type guards', () => {
  it('recognizes access refusals only on API errors', () => {
    for (const status of [401, 403, 404]) {
      expect(isAccessRefusal(new APIError(status, 'Refused'))).toBe(true);
      expect(isAccessRefusal({ status })).toBe(false);
      expect(isAccessRefusal({ status: String(status) })).toBe(false);
    }
    for (const error of [
      new APIError(412, 'Changed'),
      new APIError(500, 'Failed'),
      new ValidationError('Invalid', []),
      null,
      undefined,
    ]) {
      expect(isAccessRefusal(error)).toBe(false);
    }
  });
});
