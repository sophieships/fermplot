import { describe, expect, it } from 'vitest';
import { APIError, ValidationError } from '../api/errors';
import { getApiErrorMessage } from '../error-utils';

describe('getApiErrorMessage', () => {
  it('surfaces a string detail from an APIError body', () => {
    const error = new APIError(422, 'Unprocessable Entity', { detail: 'Unknown unit' });
    expect(getApiErrorMessage(error)).toBe('Unknown unit');
  });

  it('surfaces the first message from a FastAPI detail list', () => {
    const error = new APIError(422, 'Unprocessable Entity', {
      detail: [{ msg: 'field required', loc: ['body', 'value_numeric'] }],
    });
    expect(getApiErrorMessage(error)).toBe('field required');
  });

  it('surfaces the first Zod issue from a ValidationError', () => {
    const zodLike = { issues: [{ path: ['unit_symbol'], message: 'Provide exactly one unit' }] };
    const error = new ValidationError('Request validation failed', zodLike);
    expect(getApiErrorMessage(error)).toBe('unit_symbol: Provide exactly one unit');
  });

  it('falls back to the error message when no detail is available', () => {
    expect(getApiErrorMessage(new Error('plain error'))).toBe('plain error');
  });
});
