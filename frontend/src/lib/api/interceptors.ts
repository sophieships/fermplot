import { getMetricsAdminToken } from '@/lib/metrics-admin';

export type RequestInterceptor = (
  config: RequestInit & { url: string }
) => (RequestInit & { url: string }) | Promise<RequestInit & { url: string }>;

export type ResponseInterceptor = (
  response: Response,
  request: RequestInit & { url: string }
) => Response | Promise<Response>;

export type ErrorInterceptor = (
  error: Error,
  request: RequestInit & { url: string }
) => Error | Promise<Error>;

export class InterceptorManager {
  private requestInterceptors: RequestInterceptor[] = [];
  private responseInterceptors: ResponseInterceptor[] = [];
  private errorInterceptors: ErrorInterceptor[] = [];

  addRequestInterceptor(interceptor: RequestInterceptor): () => void {
    this.requestInterceptors.push(interceptor);
    return () => {
      const index = this.requestInterceptors.indexOf(interceptor);
      if (index >= 0) this.requestInterceptors.splice(index, 1);
    };
  }

  addResponseInterceptor(interceptor: ResponseInterceptor): () => void {
    this.responseInterceptors.push(interceptor);
    return () => {
      const index = this.responseInterceptors.indexOf(interceptor);
      if (index >= 0) this.responseInterceptors.splice(index, 1);
    };
  }

  addErrorInterceptor(interceptor: ErrorInterceptor): () => void {
    this.errorInterceptors.push(interceptor);
    return () => {
      const index = this.errorInterceptors.indexOf(interceptor);
      if (index >= 0) this.errorInterceptors.splice(index, 1);
    };
  }

  async applyRequestInterceptors(
    config: RequestInit & { url: string }
  ): Promise<RequestInit & { url: string }> {
    let currentConfig = config;
    for (const interceptor of this.requestInterceptors) {
      currentConfig = await interceptor(currentConfig);
    }
    return currentConfig;
  }

  async applyResponseInterceptors(
    response: Response,
    request: RequestInit & { url: string }
  ): Promise<Response> {
    let currentResponse = response;
    for (const interceptor of this.responseInterceptors) {
      currentResponse = await interceptor(currentResponse, request);
    }
    return currentResponse;
  }

  async applyErrorInterceptors(
    error: Error,
    request: RequestInit & { url: string }
  ): Promise<Error> {
    let currentError = error;
    for (const interceptor of this.errorInterceptors) {
      currentError = await interceptor(currentError, request);
    }
    return currentError;
  }
}

export const interceptors = new InterceptorManager();

function withHeader(
  config: RequestInit & { url: string },
  name: string,
  value: string
): RequestInit & { url: string } {
  return {
    ...config,
    headers: { ...config.headers, [name]: value },
  };
}

export const authInterceptor: RequestInterceptor = (config) => {
  let token: string | null = null;
  try {
    token = localStorage.getItem('auth_token');
  } catch {
    // localStorage not available (SSR, test environment, browser restrictions)
  }
  return token ? withHeader(config, 'Authorization', `Bearer ${token}`) : config;
};

export const metricsAdminInterceptor: RequestInterceptor = (config) => {
  const token = getMetricsAdminToken();
  return token ? withHeader(config, 'X-Admin-Token', token) : config;
};

export const csrfInterceptor: RequestInterceptor = (config) => {
  const csrfToken =
    typeof window !== 'undefined'
      ? document.querySelector<HTMLMetaElement>('meta[name="csrf-token"]')?.content
      : null;

  const isMutatingMethod = ['POST', 'PUT', 'PATCH', 'DELETE'].includes(config.method || '');
  return csrfToken && isMutatingMethod ? withHeader(config, 'X-CSRF-Token', csrfToken) : config;
};

export const requestIdInterceptor: RequestInterceptor = (config) => {
  const requestId = `${Date.now()}-${Math.random().toString(36).substr(2, 9)}`;
  return withHeader(config, 'X-Request-ID', requestId);
};

export const timingInterceptor: ResponseInterceptor = async (response, request) => {
  const timing = response.headers.get('X-Response-Time');
  if (timing && process.env.NODE_ENV === 'development') {
    console.log(`[API] ${request.method} ${request.url} - ${timing}ms`);
  }
  return response;
};

export const retryAfterInterceptor: ErrorInterceptor = async (error) => {
  if (error instanceof Error && error.message.includes('429')) {
    const retryAfter = error.message.match(/Retry-After: (\d+)/)?.[1];
    if (retryAfter) {
      console.warn(`[API] Rate limited. Retry after ${retryAfter} seconds`);
    }
  }
  return error;
};

const responseCache = new Map<string, { data: unknown; timestamp: number }>();
const CACHE_DURATION = 5 * 60 * 1000;

export const cacheInterceptor: ResponseInterceptor = async (response, request) => {
  if (request.method !== 'GET' || !response.ok) return response;

  const cacheKey = request.url;
  const clonedResponse = response.clone();
  const data = await clonedResponse.json();

  responseCache.set(cacheKey, { data, timestamp: Date.now() });

  // Clean expired cache entries
  const now = Date.now();
  for (const [key, value] of responseCache.entries()) {
    if (now - value.timestamp > CACHE_DURATION) {
      responseCache.delete(key);
    }
  }

  return response;
};

export const analyticsInterceptor: ResponseInterceptor = async (response, request) => {
  const analytics = (window as { analytics?: { track: (event: string, data: unknown) => void } })
    .analytics;

  if (typeof window !== 'undefined' && analytics) {
    analytics.track('API Call', {
      method: request.method,
      url: request.url,
      status: response.status,
      success: response.ok,
    });
  }

  return response;
};

export function setupDefaultInterceptors(): void {
  interceptors.addRequestInterceptor(authInterceptor);
  interceptors.addRequestInterceptor(metricsAdminInterceptor);
  interceptors.addRequestInterceptor(csrfInterceptor);
  interceptors.addRequestInterceptor(requestIdInterceptor);
  interceptors.addResponseInterceptor(timingInterceptor);
  interceptors.addErrorInterceptor(retryAfterInterceptor);

  if (process.env.NODE_ENV === 'development') {
    interceptors.addResponseInterceptor(analyticsInterceptor);
  }
}
