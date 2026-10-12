// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { z } from 'zod';
import { APIClient, filenameFromContentDisposition } from '../client';
import { APIError, isTimeoutError, NetworkError, ValidationError } from '../errors';

global.fetch = vi.fn();

Object.defineProperty(window, 'location', {
  value: {
    origin: 'http://localhost:3100',
  },
  writable: true,
});

describe('APIClient', () => {
  let client: APIClient;
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => {
    client = new APIClient('https://api.example.com', 5000);
    mockFetch.mockClear();
  });

  afterEach(() => vi.restoreAllMocks());

  describe('request building', () => {
    it.each([
      ['/test', undefined, 'https://api.example.com/test'],
      [
        '/test',
        { foo: 'bar', num: 123, bool: true },
        'https://api.example.com/test?foo=bar&num=123&bool=true',
      ],
      [
        '/runs',
        { tag: ['late-stage', 'priority'] },
        'https://api.example.com/runs?tag=late-stage&tag=priority',
      ],
    ])('builds %s with %j as %s', async (path, params, url) => {
      mockFetch.mockResolvedValueOnce(
        new Response(JSON.stringify({ data: 'test' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      );

      await client.get(path, params ? { params } : undefined);

      expect(mockFetch).toHaveBeenCalledWith(url, expect.any(Object));
    });

    it('captures the active workspace when a request starts', async () => {
      const workspaceA = '00000000-0000-0000-0000-000000000100';
      const workspaceB = '00000000-0000-0000-0000-000000000101';
      mockFetch.mockResolvedValueOnce(
        new Response(JSON.stringify({ data: 'test' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      );
      client.setActiveWorkspace(workspaceA);

      const request = client.get('/test');
      client.setActiveWorkspace(workspaceB);
      await request;

      const headers = new Headers(mockFetch.mock.calls[0][1]?.headers);
      expect(headers.get('X-Workspace-ID')).toBe(workspaceA);
    });

    it('supports an explicit revalidation workspace without changing the active one', async () => {
      const workspaceA = '00000000-0000-0000-0000-000000000100';
      const workspaceB = '00000000-0000-0000-0000-000000000101';
      mockFetch.mockResolvedValueOnce(
        new Response(JSON.stringify({ data: 'test' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      );
      client.setActiveWorkspace(workspaceA);

      await client.get('/auth/me', { workspaceId: workspaceB });

      const headers = new Headers(mockFetch.mock.calls[0][1]?.headers);
      expect(headers.get('X-Workspace-ID')).toBe(workspaceB);
      expect(client.getActiveWorkspace()).toBe(workspaceA);
    });

    it('aborts in-flight requests owned by the previous workspace', async () => {
      const workspaceA = '00000000-0000-0000-0000-000000000100';
      mockFetch.mockImplementationOnce(
        (_url: string, init: RequestInit) =>
          new Promise((_resolve, reject) => {
            init.signal?.addEventListener('abort', () => reject(init.signal?.reason), {
              once: true,
            });
          })
      );
      client.setActiveWorkspace(workspaceA);

      const pendingRequest = client.get('/runs');
      await vi.waitFor(() => expect(mockFetch).toHaveBeenCalledOnce());
      client.cancelWorkspaceRequests(workspaceA);

      await expect(pendingRequest).rejects.toMatchObject({
        name: 'AbortError',
        message: 'Workspace changed',
      });
      const signal = mockFetch.mock.calls[0][1]?.signal;
      expect(signal?.aborted).toBe(true);
    });

    it('keeps newer same-workspace requests tracked after cancelled requests settle', async () => {
      const workspaceA = '00000000-0000-0000-0000-000000000100';
      mockFetch.mockImplementation(
        (_url: string, init: RequestInit) =>
          new Promise((_resolve, reject) => {
            init.signal?.addEventListener('abort', () => reject(init.signal?.reason), {
              once: true,
            });
          })
      );
      client.setActiveWorkspace(workspaceA);

      const cancelledRequest = client.get('/runs/old');
      await vi.waitFor(() => expect(mockFetch).toHaveBeenCalledOnce());
      client.cancelWorkspaceRequests(workspaceA);
      const cancelledResult = expect(cancelledRequest).rejects.toMatchObject({
        name: 'AbortError',
      });

      const newerRequest = client.get('/runs/new');
      await vi.waitFor(() => expect(mockFetch).toHaveBeenCalledTimes(2));
      await cancelledResult;
      client.cancelWorkspaceRequests(workspaceA);

      await expect(newerRequest).rejects.toMatchObject({ name: 'AbortError' });
      expect(mockFetch.mock.calls[1][1]?.signal?.aborted).toBe(true);
    });

    it('honors a caller abort signal', async () => {
      const controller = new AbortController();
      mockFetch.mockImplementationOnce(
        (_url: string, init: RequestInit) =>
          new Promise((_resolve, reject) => {
            init.signal?.addEventListener('abort', () => reject(init.signal?.reason), {
              once: true,
            });
          })
      );

      const pendingRequest = client.get('/runs', {
        signal: controller.signal,
        timeout: 10_000,
        retry: { times: 1 },
      });
      await vi.waitFor(() => expect(mockFetch).toHaveBeenCalledOnce());
      controller.abort();

      try {
        await pendingRequest;
        expect.fail('Should have rejected after the caller aborts');
      } catch (error) {
        expect(error).toMatchObject({ name: 'AbortError' });
        expect(isTimeoutError(error)).toBe(false);
      }
    });

    it('retains the captured workspace across retries', async () => {
      const workspaceA = '00000000-0000-0000-0000-000000000100';
      const workspaceB = '00000000-0000-0000-0000-000000000101';
      vi.spyOn(Math, 'random').mockReturnValue(0);
      mockFetch.mockRejectedValueOnce(new TypeError('Failed to fetch')).mockResolvedValueOnce(
        new Response(JSON.stringify({ data: 'retry succeeded' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      );
      client.setActiveWorkspace(workspaceA);

      const pendingRequest = client.get('/runs', {
        retry: { times: 2, delay: 1 },
      });
      client.setActiveWorkspace(workspaceB);
      await pendingRequest;

      expect(mockFetch).toHaveBeenCalledTimes(2);
      for (const [, request] of mockFetch.mock.calls) {
        expect(new Headers(request?.headers).get('X-Workspace-ID')).toBe(workspaceA);
      }
    });

    it('cancels retry backoff before another workspace request starts', async () => {
      const workspaceA = '00000000-0000-0000-0000-000000000100';
      mockFetch.mockRejectedValueOnce(new TypeError('Failed to fetch'));
      client.setActiveWorkspace(workspaceA);

      const pendingRequest = client.get('/runs', {
        retry: { times: 2, delay: 100 },
      });
      await vi.waitFor(() => expect(mockFetch).toHaveBeenCalledOnce());
      client.cancelWorkspaceRequests(workspaceA);

      await expect(pendingRequest).rejects.toMatchObject({ name: 'AbortError' });
      await new Promise((resolve) => setTimeout(resolve, 120));
      expect(mockFetch).toHaveBeenCalledOnce();
    });
  });

  describe('HTTP methods', () => {
    it('returns a conditional 304 without trying to parse a body', async () => {
      mockFetch.mockResolvedValueOnce(
        new Response(null, { status: 304, headers: { ETag: '"revision-7"' } })
      );

      await expect(
        client.getConditional('/runs/run-a', {
          headers: { 'If-None-Match': '"revision-7"' },
          schema: z.object({ id: z.string() }),
        })
      ).resolves.toEqual({ notModified: true, etag: '"revision-7"' });
    });

    it('reads the weak validator a compressing proxy sends as the strong tag it wraps', async () => {
      const schema = z.object({ id: z.string() });
      mockFetch
        .mockResolvedValueOnce(
          new Response(JSON.stringify({ id: 'run-a' }), {
            status: 200,
            headers: { 'Content-Type': 'application/json', ETag: 'W/"revision-7"' },
          })
        )
        .mockResolvedValueOnce(
          new Response(null, { status: 304, headers: { ETag: 'W/"revision-7"' } })
        );

      await expect(client.getConditional('/runs/run-a', { schema })).resolves.toEqual({
        notModified: false,
        data: { id: 'run-a' },
        etag: '"revision-7"',
      });
      await expect(client.getConditional('/runs/run-a', { schema })).resolves.toEqual({
        notModified: true,
        etag: '"revision-7"',
      });
    });

    it('reports a header that is not an entity-tag as no ETag at all', async () => {
      mockFetch.mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 'run-a' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json', ETag: 'revision-7' },
        })
      );

      await expect(
        client.getConditional('/runs/run-a', { schema: z.object({ id: z.string() }) })
      ).resolves.toEqual({ notModified: false, data: { id: 'run-a' }, etag: null });
    });

    it('should make GET request', async () => {
      mockFetch.mockResolvedValueOnce(
        new Response(JSON.stringify({ data: 'test' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      );

      const result = await client.get('/test');

      expect(mockFetch).toHaveBeenCalledWith(
        'https://api.example.com/test',
        expect.objectContaining({ method: 'GET' })
      );
      expect(result).toEqual({ data: 'test' });
    });

    it('should make POST request with body', async () => {
      const body = { name: 'test', value: 123 };
      mockFetch.mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 1, ...body }), {
          status: 201,
          headers: { 'Content-Type': 'application/json' },
        })
      );

      const result = await client.post('/test', body);

      expect(mockFetch).toHaveBeenCalledWith(
        'https://api.example.com/test',
        expect.objectContaining({
          method: 'POST',
          body: JSON.stringify(body),
        })
      );
      const sentHeaders = new Headers(mockFetch.mock.calls[0][1].headers);
      expect(sentHeaders.get('Content-Type')).toBe('application/json');
      expect(result).toEqual({ id: 1, ...body });
    });
  });

  describe('error handling', () => {
    it.each([
      [
        'honours the abort',
        (_url: string, init: RequestInit) =>
          new Promise((_resolve, reject) => {
            init.signal?.addEventListener('abort', () => reject(init.signal?.reason), {
              once: true,
            });
          }),
      ],
      ['ignores the signal', () => new Promise(() => undefined)],
    ])('rejects with a TimeoutError when fetch %s', async (_name, implementation) => {
      mockFetch.mockImplementationOnce(implementation);

      try {
        await client.get('/runs', { timeout: 20, retry: { times: 1 } });
        expect.fail('Should have timed out');
      } catch (error) {
        expect(error).toMatchObject({
          name: 'TimeoutError',
          message: 'Request timed out after 20ms',
          timeout: 20,
        });
        expect(isTimeoutError(error)).toBe(true);
      }
    });

    it('clears its timer after a successful response', async () => {
      vi.useFakeTimers();
      mockFetch.mockResolvedValueOnce(
        new Response(JSON.stringify({ data: 'test' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      );

      try {
        await client.get('/runs', { retry: { times: 1 } });
        expect(vi.getTimerCount()).toBe(0);
      } finally {
        vi.useRealTimers();
      }
    });

    it('retries a timed-out attempt under the default policy', async () => {
      mockFetch
        .mockImplementationOnce(
          (_url: string, init: RequestInit) =>
            new Promise((_resolve, reject) => {
              init.signal?.addEventListener('abort', () => reject(init.signal?.reason), {
                once: true,
              });
            })
        )
        .mockResolvedValueOnce(
          new Response(JSON.stringify({ data: 'retry succeeded' }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          })
        );

      await expect(
        client.get('/runs', { timeout: 20, retry: { times: 2, delay: 1 } })
      ).resolves.toEqual({ data: 'retry succeeded' });
      expect(mockFetch).toHaveBeenCalledTimes(2);
    });

    it('does not resend a write without an idempotency key', async () => {
      mockFetch.mockResolvedValue(
        new Response(JSON.stringify({ detail: 'boom' }), {
          status: 500,
          statusText: 'Server Error',
          headers: { 'Content-Type': 'application/json' },
        })
      );

      await expect(
        client.post('/analysis-runs', { run_id: 'r' }, { retry: { times: 3, delay: 1 } })
      ).rejects.toBeInstanceOf(APIError);
      expect(mockFetch).toHaveBeenCalledTimes(1);
    });

    it('resends a write that carries an idempotency key', async () => {
      mockFetch
        .mockResolvedValueOnce(
          new Response(JSON.stringify({ detail: 'boom' }), {
            status: 500,
            statusText: 'Server Error',
            headers: { 'Content-Type': 'application/json' },
          })
        )
        .mockResolvedValueOnce(
          new Response(JSON.stringify({ data: 'retry succeeded' }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          })
        );

      await expect(
        client.post(
          '/analysis-runs',
          { run_id: 'r' },
          { headers: { 'Idempotency-Key': 'key-1' }, retry: { times: 2, delay: 1 } }
        )
      ).resolves.toEqual({ data: 'retry succeeded' });
      expect(mockFetch).toHaveBeenCalledTimes(2);
    });

    it('should throw APIError for non-ok responses', async () => {
      mockFetch.mockResolvedValueOnce(
        new Response(JSON.stringify({ error: 'Not found' }), {
          status: 404,
          statusText: 'Not Found',
          headers: { 'Content-Type': 'application/json' },
        })
      );

      try {
        await client.get('/test', { retry: { times: 1 } });
        expect.fail('Should have thrown APIError');
      } catch (error) {
        expect(error).toBeInstanceOf(APIError);
        expect(error).toMatchObject({
          status: 404,
          statusText: 'Not Found',
          body: { error: 'Not found' },
        });
      }
    });

    it('should throw NetworkError for network failures', async () => {
      mockFetch.mockRejectedValueOnce(new TypeError('Failed to fetch'));

      try {
        await client.get('/test', { retry: { times: 1 } });
        expect.fail('Should have thrown NetworkError');
      } catch (error) {
        expect(error).toBeInstanceOf(NetworkError);
        expect((error as NetworkError).message).toBe('Network request failed');
      }
    });

    it('classifies a WebKit fetch failure as a NetworkError', async () => {
      mockFetch.mockRejectedValueOnce(new TypeError('Load failed'));

      await expect(client.get('/test', { retry: { times: 1 } })).rejects.toBeInstanceOf(
        NetworkError
      );
    });

    it('retries a WebKit fetch failure', async () => {
      mockFetch.mockRejectedValueOnce(new TypeError('Load failed')).mockResolvedValueOnce(
        new Response(JSON.stringify({ data: 'retry succeeded' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      );

      await expect(client.get('/test', { retry: { times: 2, delay: 1 } })).resolves.toEqual({
        data: 'retry succeeded',
      });
      expect(mockFetch).toHaveBeenCalledTimes(2);
    });

    it('should throw ValidationError for invalid response data', async () => {
      const schema = z.object({
        id: z.number(),
        name: z.string(),
      });

      mockFetch.mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 'not-a-number', name: 123 }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      );

      try {
        await client.get('/test', { schema, retry: { times: 1 } });
        expect.fail('Should have thrown ValidationError');
      } catch (error) {
        expect(error).toBeInstanceOf(ValidationError);
        expect((error as ValidationError).message).toBe('Response validation failed');
      }
    });
  });

  describe('response handling', () => {
    it('should handle empty responses', async () => {
      mockFetch.mockResolvedValueOnce(
        new Response('', {
          status: 204,
          headers: { 'Content-Length': '0' },
        })
      );

      const result = await client.delete('/test');

      expect(result).toBeNull();
    });

    it('should handle non-JSON responses', async () => {
      mockFetch.mockResolvedValueOnce(
        new Response('Plain text response', {
          status: 200,
          headers: { 'Content-Type': 'text/plain' },
        })
      );

      const result = await client.get('/test');

      expect(result).toBe('Plain text response');
    });

    it('should validate response with schema', async () => {
      const schema = z.object({
        id: z.number(),
        name: z.string(),
      });

      mockFetch.mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 1, name: 'Test' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      );

      const result = await client.get('/test', { schema });

      expect(result).toEqual({ id: 1, name: 'Test' });
    });
  });

  describe('file upload', () => {
    it('should upload files with FormData', async () => {
      const file = new File(['content'], 'test.txt', { type: 'text/plain' });
      const formData = new FormData();
      formData.append('file', file);

      mockFetch.mockResolvedValueOnce(
        new Response(JSON.stringify({ fileId: '123' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      );

      const result = await client.upload('/upload', formData, {
        headers: { 'Idempotency-Key': 'ui-key' },
      });

      expect(mockFetch).toHaveBeenCalledWith(
        'https://api.example.com/upload',
        expect.objectContaining({
          method: 'POST',
          body: formData,
        })
      );
      // fetch sets multipart/form-data with the boundary itself; a preset type breaks the body.
      const sentHeaders = new Headers(mockFetch.mock.calls[0][1].headers);
      expect(sentHeaders.has('Content-Type')).toBe(false);
      expect(sentHeaders.get('Idempotency-Key')).toBe('ui-key');
      expect(result).toEqual({ fileId: '123' });
    });
  });

  describe('blob download', () => {
    function zipResponse(disposition?: string): Response {
      return new Response(new Blob(['PK'], { type: 'application/zip' }), {
        status: 200,
        headers: {
          'Content-Type': 'application/zip',
          ...(disposition ? { 'Content-Disposition': disposition } : {}),
        },
      });
    }

    it('sends the workspace header and returns the blob with its filename', async () => {
      client.setActiveWorkspace('workspace-1');
      mockFetch.mockResolvedValueOnce(zipResponse('attachment; filename="run-a-1234abcd.zip"'));

      const result = await client.getBlob('/runs/run-a/export', {
        params: { include: 'metadata,timeseries' },
      });

      expect(mockFetch).toHaveBeenCalledWith(
        'https://api.example.com/runs/run-a/export?include=metadata%2Ctimeseries',
        expect.objectContaining({ method: 'GET' })
      );
      const sentHeaders = new Headers(mockFetch.mock.calls[0][1].headers);
      expect(sentHeaders.get('X-Workspace-ID')).toBe('workspace-1');
      expect(result.filename).toBe('run-a-1234abcd.zip');
      expect(await result.blob.text()).toBe('PK');
    });

    it('surfaces an error status instead of handing back an error page as a file', async () => {
      mockFetch.mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: 'nope' }), {
          status: 403,
          headers: { 'Content-Type': 'application/json' },
        })
      );

      await expect(client.getBlob('/runs/run-a/export')).rejects.toThrow(APIError);
    });
  });
});

describe('filenameFromContentDisposition', () => {
  it.each([
    ['attachment; filename="run-a.zip"', 'run-a.zip'],
    ['attachment; filename=run-a.zip', 'run-a.zip'],
    ["attachment; filename*=UTF-8''run%20a.zip", 'run a.zip'],
    ['attachment; filename="fallback.zip"; filename*=UTF-8\'\'run%20a.zip', 'run a.zip'],
    ['attachment; filename="../../etc/passwd"', 'passwd'],
    ['attachment', null],
    [null, null],
    ["attachment; filename*=UTF-8''run%zz.zip", 'run%zz.zip'],
    ['attachment; filename="dir/"', null],
  ])('reads %j as %j', (header, expected) => {
    expect(filenameFromContentDisposition(header)).toBe(expected);
  });
});
