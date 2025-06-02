import { describe, it, expect, vi, beforeEach } from 'vitest';
import { APIClient } from '../client';
import { APIError, NetworkError, ValidationError } from '../errors';
import { z } from 'zod';

// Mock fetch
global.fetch = vi.fn();

// Mock window.location.origin for URL construction
Object.defineProperty(window, 'location', {
  value: {
    origin: 'http://localhost:3000',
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

  describe('request building', () => {
    it('should build URL with base URL', async () => {
      mockFetch.mockResolvedValueOnce(
        new Response(JSON.stringify({ data: 'test' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      );

      await client.get('/test');

      expect(mockFetch).toHaveBeenCalledWith(
        'https://api.example.com/test',
        expect.any(Object)
      );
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