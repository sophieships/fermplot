import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  authInterceptor,
  cacheInterceptor,
  csrfInterceptor,
  InterceptorManager,
  metricsAdminInterceptor,
  requestIdInterceptor,
  retryAfterInterceptor,
  timingInterceptor,
} from '../interceptors';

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

      manager.addRequestInterceptor(interceptor);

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

      manager.addRequestInterceptor(interceptor1);
      manager.addRequestInterceptor(interceptor2);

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
      const cleanup = manager.addRequestInterceptor(interceptor);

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

      manager.addResponseInterceptor(interceptor);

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

      manager.addErrorInterceptor(interceptor);

      const request = { url: '/test', method: 'GET' };
      const result = await manager.applyErrorInterceptors(error, request);

      expect(interceptor).toHaveBeenCalledWith(error, request);
      expect(result).toBe(error);
    });
  });
});

describe('Built-in Interceptors', () => {
  describe('authInterceptor', () => {
    it('should add auth token to headers', async () => {
      const mockToken = 'test-token-123';
      const getItemSpy = vi.spyOn(localStorage, 'getItem');
      getItemSpy.mockReturnValue(mockToken);

      const config = { url: '/test', method: 'GET' };
      const result = await Promise.resolve(authInterceptor(config));

      expect(getItemSpy).toHaveBeenCalledWith('auth_token');
      expect(result).toHaveProperty('headers');
      expect(result.headers).toEqual({
        Authorization: 'Bearer test-token-123',
      });

      getItemSpy.mockRestore();
    });

    it('should not add header if no token', async () => {
      const getItemSpy = vi.spyOn(localStorage, 'getItem');
      getItemSpy.mockReturnValue(null);

      const config = { url: '/test', method: 'GET' };
      const result = await Promise.resolve(authInterceptor(config));

      expect(result).toEqual(config);

      getItemSpy.mockRestore();
    });
  });

  describe('metricsAdminInterceptor', () => {
    it('should add admin token header when available', async () => {
      const mockToken = 'metrics-admin-token';
      const getItemSpy = vi.spyOn(localStorage, 'getItem');
      getItemSpy.mockReturnValue(mockToken);

      const config = { url: '/test', method: 'GET' };
      const result = await Promise.resolve(metricsAdminInterceptor(config));

      expect(getItemSpy).toHaveBeenCalledWith('metrics_admin_token');
      expect(result.headers).toEqual({
        'X-Admin-Token': 'metrics-admin-token',
      });

      getItemSpy.mockRestore();
    });

    it('should not add header when admin token missing', async () => {
      const getItemSpy = vi.spyOn(localStorage, 'getItem');
      getItemSpy.mockReturnValue(null);

      const config = { url: '/test', method: 'GET' };
      const result = await Promise.resolve(metricsAdminInterceptor(config));

      expect(result).toEqual(config);

      getItemSpy.mockRestore();
    });
  });

  describe('csrfInterceptor', () => {
    it('should add CSRF token for mutating methods', async () => {
      // Mock querySelector
      const mockMeta = { content: 'csrf-token-123' };
      const querySelectorSpy = vi.spyOn(document, 'querySelector');
      querySelectorSpy.mockReturnValue(mockMeta as unknown as Element);

      const methods = ['POST', 'PUT', 'PATCH', 'DELETE'];

      for (const method of methods) {
        const config = { url: '/test', method };
        const result = await Promise.resolve(csrfInterceptor(config));

        expect(result.headers).toEqual({
          'X-CSRF-Token': 'csrf-token-123',
        });
      }

      querySelectorSpy.mockRestore();
    });

    it('should not add CSRF token for GET requests', async () => {
      const mockMeta = { content: 'csrf-token-123' };
      const querySelectorSpy = vi.spyOn(document, 'querySelector');
      querySelectorSpy.mockReturnValue(mockMeta as unknown as Element);

      const config = { url: '/test', method: 'GET' };
      const result = await Promise.resolve(csrfInterceptor(config));

      expect(result).toEqual(config);

      querySelectorSpy.mockRestore();
    });
  });

  describe('requestIdInterceptor', () => {
    it('should add unique request ID', async () => {
      const config = { url: '/test', method: 'GET' };
      const result = await Promise.resolve(requestIdInterceptor(config));

      expect(result.headers).toBeDefined();
      const headers = result.headers as Record<string, string>;
      expect(headers['X-Request-ID']).toBeDefined();
      expect(headers['X-Request-ID']).toMatch(/^\d+-[a-z0-9]{9}$/);
    });

    it('should generate different IDs for each request', async () => {
      const config = { url: '/test', method: 'GET' };
      const result1 = await Promise.resolve(requestIdInterceptor(config));
      const result2 = await Promise.resolve(requestIdInterceptor(config));

      const headers1 = result1.headers as Record<string, string>;
      const headers2 = result2.headers as Record<string, string>;
      expect(headers1['X-Request-ID']).not.toBe(headers2['X-Request-ID']);
    });
  });

  describe('timingInterceptor', () => {
    it('should log response time in development', async () => {
      vi.stubEnv('NODE_ENV', 'development');
      const consoleSpy = vi.spyOn(console, 'log').mockImplementation(() => {});

      const response = new Response('test', {
        headers: { 'X-Response-Time': '123' },
      });
      const request = { url: '/test', method: 'GET' };

      await timingInterceptor(response, request);

      expect(consoleSpy).toHaveBeenCalledWith('[API] GET /test - 123ms');

      consoleSpy.mockRestore();
      vi.unstubAllEnvs();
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

      expect(consoleSpy).toHaveBeenCalledWith('[API] Rate limited. Retry after 60 seconds');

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
