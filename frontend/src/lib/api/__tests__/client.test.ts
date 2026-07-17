import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { z } from 'zod';
import { APIClient } from '../client';
import { APIError, NetworkError, ValidationError } from '../errors';

// Mock fetch
global.fetch = vi.fn();

// Mock window.location.origin for URL construction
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
    it('should build URL with base URL', async () => {
      mockFetch.mockResolvedValueOnce(
        new Response(JSON.stringify({ data: 'test' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      );

      await client.get('/test');

      expect(mockFetch).toHaveBeenCalledWith('https://api.example.com/test', expect.any(Object));
    });

    it('should append query parameters', async () => {
      mockFetch.mockResolvedValueOnce(
        new Response(JSON.stringify({ data: 'test' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      );

      await client.get('/test', {
        params: { foo: 'bar', num: 123, bool: true },
      });

      expect(mockFetch).toHaveBeenCalledWith(
        'https://api.example.com/test?foo=bar&num=123&bool=true',
        expect.any(Object)
      );
    });

    it('repeats array query parameters', async () => {
      mockFetch.mockResolvedValueOnce(
        new Response(JSON.stringify({ data: 'test' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      );

      await client.get('/runs', {
        params: { tag: ['late-stage', 'priority'] },
      });

      expect(mockFetch).toHaveBeenCalledWith(
        'https://api.example.com/runs?tag=late-stage&tag=priority',
        expect.any(Object)
      );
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
      expect(headers.get('Authorization')).toBeNull();
      expect(headers.get('X-CSRF-Token')).toBeNull();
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

      await expect(pendingRequest).rejects.toMatchObject({ name: 'AbortError' });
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

      const pendingRequest = client.get('/runs', { signal: controller.signal });
      await vi.waitFor(() => expect(mockFetch).toHaveBeenCalledOnce());
      controller.abort();

      await expect(pendingRequest).rejects.toMatchObject({ name: 'AbortError' });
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
      expect(result).toEqual({ id: 1, ...body });
    });
  });

  describe('error handling', () => {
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

      const result = await client.upload('/upload', formData);

      expect(mockFetch).toHaveBeenCalledWith(
        'https://api.example.com/upload',
        expect.objectContaining({
          method: 'POST',
          body: formData,
        })
      );
      expect(result).toEqual({ fileId: '123' });
    });
  });
});
