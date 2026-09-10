import { describe, expect, it } from 'vitest';
import { APIError, NetworkError, ValidationError } from '../api/errors';
import { retryUnlessRefused } from '../query-client';

describe('query retries', () => {
  it('retries once except for nominal access refusals', () => {
    for (const status of [401, 403, 404]) {
      expect(retryUnlessRefused(0, new APIError(status, 'Refused'))).toBe(false);
    }
    for (const error of [
      new APIError(412, 'Changed'),
      new APIError(500, 'Failed'),
      new NetworkError('Offline'),
      new ValidationError('Invalid response', []),
      { status: 403 },
      new Error('Unknown'),
    ]) {
      expect(retryUnlessRefused(0, error)).toBe(true);
      expect(retryUnlessRefused(1, error)).toBe(false);
    }
  });
});
