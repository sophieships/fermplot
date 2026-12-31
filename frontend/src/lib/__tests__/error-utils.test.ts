import { afterEach, describe, expect, it, vi } from 'vitest';
import { APIError, ValidationError } from '../api/errors';
import {
  describeError,
  getApiErrorMessage,
  isChunkLoadError,
  logError,
  serializeError,
} from '../error-utils';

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

  it('replaces a proxy error page with a sentence about the outage', () => {
    const nginx502 =
      '<html>\r\n<head><title>502 Bad Gateway</title></head>\r\n<body>\r\n' +
      '<center><h1>502 Bad Gateway</h1></center>\r\n<hr><center>nginx</center>\r\n' +
      '</body>\r\n</html>\r\n';
    expect(getApiErrorMessage(new APIError(502, 'Bad Gateway', nginx502))).toBe(
      'The server is unavailable. Try again shortly.'
    );
  });

  it('replaces a proxy upload-size page with the size limit', () => {
    const nginx413 =
      '<html>\r\n<head><title>413 Request Entity Too Large</title></head>\r\n<body>\r\n' +
      '<center><h1>413 Request Entity Too Large</h1></center>\r\n' +
      '<hr><center>nginx</center>\r\n</body>\r\n</html>\r\n';
    expect(getApiErrorMessage(new APIError(413, 'Request Entity Too Large', nginx413))).toBe(
      'This file exceeds the upload size limit. Export a smaller file.'
    );
  });

  it('replaces the framework text of an unhandled 500', () => {
    const error = new APIError(500, 'Internal Server Error', 'Internal Server Error');
    expect(getApiErrorMessage(error)).toBe(
      'The server could not complete that. Try again shortly.'
    );
  });

  it('keeps the detail the server chose for a 503', () => {
    const error = new APIError(503, 'Service Unavailable', { detail: 'Backend is starting' });
    expect(getApiErrorMessage(error)).toBe('Backend is starting');
  });

  it('surfaces a plain-text client error body', () => {
    expect(getApiErrorMessage(new APIError(429, 'Too Many Requests', 'quota exceeded'))).toBe(
      'quota exceeded'
    );
  });

  it('falls back to the error message when no detail is available', () => {
    expect(getApiErrorMessage(new Error('plain error'))).toBe('plain error');
  });

  it('keeps server diagnostics out of user messages', () => {
    const error = new APIError(409, 'Conflict', {
      detail: 'Traceback (most recent call last)\nFile "worker.py"',
    });
    expect(getApiErrorMessage(error)).toBe(
      'The request could not be completed. Check your entries and try again.'
    );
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
      'Error occurred: identity request failed',
      expect.objectContaining({
        error: expect.objectContaining({
          name: 'Error',
          message: 'identity request failed',
        }),
        context: { operation: 'auth.me' },
      })
    );
  });

  it('leads the console line with the response detail rather than "Object"', () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);

    logError(
      new APIError(422, 'Unprocessable Entity', {
        detail: {
          message: 'Comparison compatibility check failed',
          warnings: [{ code: 'missing_anchor', message: "No event 'inoculation' on this run." }],
        },
      }),
      { context: 'ComparisonView.loadComparison' }
    );

    expect(consoleError.mock.calls[0][0]).toBe(
      'Error occurred: APIError: API Error: 422 Unprocessable Entity — ' +
        "Comparison compatibility check failed: No event 'inoculation' on this run."
    );
  });
});

describe('describeError', () => {
  it('joins every entry of a FastAPI validation detail list', () => {
    const error = new APIError(422, 'Unprocessable Entity', {
      detail: [
        { msg: 'field required', loc: ['body', 'run_ids'] },
        { msg: 'value is not a valid uuid', loc: ['body', 'run_ids', 0] },
      ],
    });

    expect(describeError(error)).toContain('field required; value is not a valid uuid');
  });

  it('surfaces a string detail and a bare message body', () => {
    expect(
      describeError(new APIError(503, 'Service Unavailable', { detail: 'Backend starting' }))
    ).toBe('APIError: API Error: 503 Service Unavailable — Backend starting');
    expect(describeError(new APIError(500, 'Internal Server Error', { message: 'boom' }))).toBe(
      'APIError: API Error: 500 Internal Server Error — boom'
    );
  });

  it('surfaces the first Zod issue behind a ValidationError', () => {
    const error = new ValidationError('Response validation failed', {
      issues: [{ path: ['runs', 0, 'id'], message: 'Invalid uuid' }],
    });

    expect(describeError(error)).toBe(
      'ValidationError: Response validation failed — runs.0.id: Invalid uuid'
    );
  });

  it('caps a runaway detail so one log line cannot flood the console', () => {
    const error = new APIError(400, 'Bad Request', { detail: 'x'.repeat(900) });

    const described = describeError(error);

    expect(described.endsWith('…')).toBe(true);
    expect(described.length).toBeLessThan(600);
  });

  it('describes a non-Error rejection without inventing a name', () => {
    expect(describeError('socket hang up')).toBe('socket hang up');
    expect(describeError(new Error('plain'))).toBe('plain');
  });
});

describe('isChunkLoadError', () => {
  it('recognizes a failed dynamic import in each browser', () => {
    expect(
      isChunkLoadError(new Error('Failed to fetch dynamically imported module: /assets/x.js'))
    ).toBe(true);
    expect(isChunkLoadError(new TypeError('error loading dynamically imported module'))).toBe(true);
    expect(isChunkLoadError(new TypeError('Importing a module script failed.'))).toBe(true);
  });

  it('leaves ordinary render errors to the normal retry path', () => {
    expect(isChunkLoadError(new Error('Cannot read properties of undefined'))).toBe(false);
    expect(isChunkLoadError(new APIError(500, 'Internal Server Error'))).toBe(false);
    expect(isChunkLoadError('Failed to fetch dynamically imported module')).toBe(false);
  });
});
