import { afterEach, describe, expect, it, vi } from 'vitest';
import { APIError, ValidationError } from '../api/errors';
import { getApiErrorMessage, isChunkLoadError, logError, serializeError } from '../error-utils';

afterEach(() => vi.restoreAllMocks());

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

  it('serializes error fields that JSON would otherwise discard', () => {
    const error = new APIError(503, 'Service Unavailable', {
      detail: 'Backend is starting',
    });

    expect(serializeError(error)).toMatchObject({
      name: 'APIError',
      message: 'API Error: 503 Service Unavailable',
      status: 503,
      statusText: 'Service Unavailable',
      body: { detail: 'Backend is starting' },
    });
  });

  it('logs a plain diagnostic object instead of a raw Error', () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);

    logError(new Error('identity request failed'), { operation: 'auth.me' });

    expect(consoleError).toHaveBeenCalledWith(
      'Error occurred:',
      expect.objectContaining({
        error: expect.objectContaining({
          name: 'Error',
          message: 'identity request failed',
        }),
        context: { operation: 'auth.me' },
      })
    );
  });
});

describe('isChunkLoadError', () => {
  it('recognizes webpack chunk failures by name and by message', () => {
    const named = new Error('boom');
    named.name = 'ChunkLoadError';

    expect(isChunkLoadError(named)).toBe(true);
    expect(isChunkLoadError(new Error('Loading chunk 4821 failed.'))).toBe(true);
    expect(
      isChunkLoadError(new Error('Failed to fetch dynamically imported module: /_next/x.js'))
    ).toBe(true);
  });

  it('leaves ordinary render errors to the normal retry path', () => {
    expect(isChunkLoadError(new Error('Cannot read properties of undefined'))).toBe(false);
    expect(isChunkLoadError(new APIError(500, 'Internal Server Error'))).toBe(false);
    expect(isChunkLoadError('Loading chunk 1 failed.')).toBe(false);
  });
});
