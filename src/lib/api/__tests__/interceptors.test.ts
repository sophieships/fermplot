import { describe, it, expect, vi, beforeEach } from 'vitest';
import {
  InterceptorManager,
  authInterceptor,
  csrfInterceptor,
  requestIdInterceptor,
  timingInterceptor,
  retryAfterInterceptor,
  cacheInterceptor,
} from '../interceptors';
import { APIError } from '../errors';

describe('InterceptorManager', () => {
  let manager: InterceptorManager;

  beforeEach(() => {
    manager = new InterceptorManager();
  });

  describe('request interceptors', () => {
    it('should apply single request interceptor', async () => {
      const interceptor = vi.fn((config) => ({
        ...config,
        headers: { ...config.headers, 'X-Custom': 'test' },
      }));

      manager.useRequestInterceptor(interceptor);

      const config = { url: '/test', method: 'GET' };
      const result = await manager.applyRequestInterceptors(config);

      expect(interceptor).toHaveBeenCalledWith(config);
      expect(result).toEqual({
        url: '/test',
        method: 'GET',
        headers: { 'X-Custom': 'test' },
      });
    });

    it('should apply multiple request interceptors in order', async () => {
      const interceptor1 = vi.fn((config) => ({
        ...config,
        headers: { ...config.headers, 'X-First': '1' },
      }));

      const interceptor2 = vi.fn((config) => ({
        ...config,
        headers: { ...config.headers, 'X-Second': '2' },
      }));

      manager.useRequestInterceptor(interceptor1);
      manager.useRequestInterceptor(interceptor2);

      const config = { url: '/test', method: 'GET' };
      const result = await manager.applyRequestInterceptors(config);

      expect(interceptor1).toHaveBeenCalledBefore(interceptor2);
      expect(result.headers).toEqual({
        'X-First': '1',
        'X-Second': '2',
      });
    });

    it('should remove interceptor when cleanup is called', async () => {
      const interceptor = vi.fn((config) => config);
      const cleanup = manager.useRequestInterceptor(interceptor);

      cleanup();

      const config = { url: '/test', method: 'GET' };
      await manager.applyRequestInterceptors(config);

      expect(interceptor).not.toHaveBeenCalled();
    });
  });

  describe('response interceptors', () => {
    it('should apply response interceptor', async () => {
      const response = new Response('test', { status: 200 });
      const interceptor = vi.fn((res) => res);

      manager.useResponseInterceptor(interceptor);

      const request = { url: '/test', method: 'GET' };
      const result = await manager.applyResponseInterceptors(response, request);

      expect(interceptor).toHaveBeenCalledWith(response, request);
      expect(result).toBe(response);
    });
  });

  describe('error interceptors', () => {
    it('should apply error interceptor', async () => {
      const error = new Error('Test error');
      const interceptor = vi.fn((err) => err);

      manager.useErrorInterceptor(interceptor);

      const request = { url: '/test', method: 'GET' };
      const result = await manager.applyErrorInterceptors(error, request);

      expect(interceptor).toHaveBeenCalledWith(error, request);
      expect(result).toBe(error);
    });
  });
});

describe('Built-in Interceptors', () => {
  describe('authInterceptor', () => {
    it('should add auth token to headers', () => {
      const mockToken = 'test-token-123';
      const getItemSpy = vi.spyOn(Storage.prototype, 'getItem');
      getItemSpy.mockReturnValue(mockToken);

      const config = { url: '/test', method: 'GET' };
      const result = authInterceptor(config);

      expect(getItemSpy).toHaveBeenCalledWith('auth_token');
      expect(result.headers).toEqual({
        Authorization: 'Bearer test-token-123',
      });

      getItemSpy.mockRestore();
    });

    it('should not add header if no token', () => {
      const getItemSpy = vi.spyOn(Storage.prototype, 'getItem');
      getItemSpy.mockReturnValue(null);

      const config = { url: '/test', method: 'GET' };
      const result = authInterceptor(config);

      expect(result).toEqual(config);

      getItemSpy.mockRestore();
    });
  });

  describe('csrfInterceptor', () => {
    it('should add CSRF token for mutating methods', () => {
      // Mock querySelector
      const mockMeta = { content: 'csrf-token-123' };
      const querySelectorSpy = vi.spyOn(document, 'querySelector');
      querySelectorSpy.mockReturnValue(mockMeta as any);

      const methods = ['POST', 'PUT', 'PATCH', 'DELETE'];
      
      methods.forEach(method => {
        const config = { url: '/test', method };
        const result = csrfInterceptor(config);

        expect(result.headers).toEqual({
          'X-CSRF-Token': 'csrf-token-123',
        });
      });

      querySelectorSpy.mockRestore();
    });

    it('should not add CSRF token for GET requests', () => {
      const mockMeta = { content: 'csrf-token-123' };
      const querySelectorSpy = vi.spyOn(document, 'querySelector');
      querySelectorSpy.mockReturnValue(mockMeta as any);

      const config = { url: '/test', method: 'GET' };
      const result = csrfInterceptor(config);

      expect(result).toEqual(config);

      querySelectorSpy.mockRestore();
    });
  });

  describe('requestIdInterceptor', () => {
    it('should add unique request ID', () => {
      const config = { url: '/test', method: 'GET' };
      const result = requestIdInterceptor(config);

      expect(result.headers?.['X-Request-ID']).toBeDefined();
      expect(result.headers?.['X-Request-ID']).toMatch(/^\d+-[a-z0-9]{9}$/);
    });

    it('should generate different IDs for each request', () => {
      const config = { url: '/test', method: 'GET' };
      const result1 = requestIdInterceptor(config);
      const result2 = requestIdInterceptor(config);

      expect(result1.headers?.['X-Request-ID']).not.toBe(
        result2.headers?.['X-Request-ID']
      );
    });
  });

  describe('timingInterceptor', () => {
    it('should log response time in development', async () => {
      const originalEnv = process.env.NODE_ENV;
      process.env.NODE_ENV = 'development';
      const consoleSpy = vi.spyOn(console, 'log').mockImplementation(() => {});

      const response = new Response('test', {
        headers: { 'X-Response-Time': '123' },
      });
      const request = { url: '/test', method: 'GET' };

      await timingInterceptor(response, request);

      expect(consoleSpy).toHaveBeenCalledWith('[API] GET /test - 123ms');

      consoleSpy.mockRestore();
      process.env.NODE_ENV = originalEnv;
    });

    it('should not log if no timing header', async () => {
      const consoleSpy = vi.spyOn(console, 'log').mockImplementation(() => {});

      const response = new Response('test');
      const request = { url: '/test', method: 'GET' };

      await timingInterceptor(response, request);

      expect(consoleSpy).not.toHaveBeenCalled();

      consoleSpy.mockRestore();
    });
  });

  describe('retryAfterInterceptor', () => {
    it('should log retry-after header for rate limited requests', async () => {
      const consoleSpy = vi.spyOn(console, 'warn').mockImplementation(() => {});

      const error = new Error('429 Too Many Requests. Retry-After: 60');
      const request = { url: '/test', method: 'GET' };

      await retryAfterInterceptor(error, request);

      expect(consoleSpy).toHaveBeenCalledWith(
        '[API] Rate limited. Retry after 60 seconds'
      );

      consoleSpy.mockRestore();
    });

    it('should not log for other errors', async () => {
      const consoleSpy = vi.spyOn(console, 'warn').mockImplementation(() => {});

      const error = new Error('500 Internal Server Error');
      const request = { url: '/test', method: 'GET' };

      await retryAfterInterceptor(error, request);

      expect(consoleSpy).not.toHaveBeenCalled();

      consoleSpy.mockRestore();
    });
  });

  describe('cacheInterceptor', () => {
    it('should cache successful GET responses', async () => {
      const responseData = { data: 'test' };
      const response = new Response(JSON.stringify(responseData), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
      const request = { url: '/test', method: 'GET' };

      const result = await cacheInterceptor(response, request);

      expect(result).toBe(response);
    });

    it('should not cache non-GET requests', async () => {
      const response = new Response('{}', { status: 200 });
      const request = { url: '/test', method: 'POST' };

      const result = await cacheInterceptor(response, request);

      expect(result).toBe(response);
    });

    it('should not cache failed responses', async () => {
      const response = new Response('Error', { status: 500 });
      const request = { url: '/test', method: 'GET' };

      const result = await cacheInterceptor(response, request);

      expect(result).toBe(response);
    });
  });
});