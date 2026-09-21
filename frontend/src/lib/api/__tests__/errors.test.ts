import { describe, expect, it } from 'vitest';
import {
  APIError,
  isAPIError,
  isAccessRefusal,
  isNetworkError,
  isTimeoutError,
  isValidationError,
  NetworkError,
  TimeoutError,
  ValidationError,
} from '../errors';

const errorsByKind = {
  APIError: new APIError(404, 'Not Found'),
  NetworkError: new NetworkError('Failed'),
  ValidationError: new ValidationError('Invalid', []),
  TimeoutError: new TimeoutError('Timeout', 5000),
};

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

  it.each([
    { kind: 'APIError', guard: isAPIError },
    { kind: 'NetworkError', guard: isNetworkError },
    { kind: 'ValidationError', guard: isValidationError },
    { kind: 'TimeoutError', guard: isTimeoutError },
  ])('$kind is recognized by its own guard and by no other', ({ kind, guard }) => {
    for (const [candidate, error] of Object.entries(errorsByKind)) {
      expect(guard(error), candidate).toBe(candidate === kind);
    }
    expect(guard(new Error('Generic'))).toBe(false);
    expect(guard(null)).toBe(false);
    expect(guard(undefined)).toBe(false);
  });
});
