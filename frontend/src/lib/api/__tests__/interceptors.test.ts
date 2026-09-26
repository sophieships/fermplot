import { beforeEach, describe, expect, it, vi } from 'vitest';
import { InterceptorManager } from '../interceptors';

describe('InterceptorManager', () => {
  let manager: InterceptorManager;

  beforeEach(() => {
    manager = new InterceptorManager();
  });

  describe('request interceptors', () => {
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
      expect(interceptor1).toHaveBeenCalledWith(config);
      expect(result).toEqual({
        ...config,
        headers: { 'X-First': '1', 'X-Second': '2' },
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
