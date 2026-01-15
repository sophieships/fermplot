import { getMetricsAdminToken } from '@/lib/metrics-admin';

// Request interceptor types
export type RequestInterceptor = (
  config: RequestInit & { url: string }
) => (RequestInit & { url: string }) | Promise<RequestInit & { url: string }>;

// Response interceptor types
export type ResponseInterceptor = (
  response: Response,
  request: RequestInit & { url: string }
) => Response | Promise<Response>;

// Error interceptor types
export type ErrorInterceptor = (
  error: Error,
  request: RequestInit & { url: string }
) => Error | Promise<Error>;

// Interceptor manager
export class InterceptorManager {
  private requestInterceptors: RequestInterceptor[] = [];
  private responseInterceptors: ResponseInterceptor[] = [];
  private errorInterceptors: ErrorInterceptor[] = [];

  // Add request interceptor
  addRequestInterceptor(interceptor: RequestInterceptor) {
    this.requestInterceptors.push(interceptor);
    return () => {
      const index = this.requestInterceptors.indexOf(interceptor);
      if (index >= 0) {
        this.requestInterceptors.splice(index, 1);
      }
    };
  }

  // Add response interceptor
  addResponseInterceptor(interceptor: ResponseInterceptor) {
    this.responseInterceptors.push(interceptor);
    return () => {
      const index = this.responseInterceptors.indexOf(interceptor);
      if (index >= 0) {
        this.responseInterceptors.splice(index, 1);
      }
    };
  }

  // Add error interceptor
  addErrorInterceptor(interceptor: ErrorInterceptor) {
    this.errorInterceptors.push(interceptor);
    return () => {
      const index = this.errorInterceptors.indexOf(interceptor);
      if (index >= 0) {
        this.errorInterceptors.splice(index, 1);
      }
    };
  }

  // Apply request interceptors
  async applyRequestInterceptors(config: RequestInit & { url: string }) {
    let currentConfig = config;
    for (const interceptor of this.requestInterceptors) {
      currentConfig = await interceptor(currentConfig);
    }
    return currentConfig;
  }

  // Apply response interceptors
  async applyResponseInterceptors(response: Response, request: RequestInit & { url: string }) {
    let currentResponse = response;
    for (const interceptor of this.responseInterceptors) {
      currentResponse = await interceptor(currentResponse, request);
    }
    return currentResponse;
  }

  // Apply error interceptors
  async applyErrorInterceptors(error: Error, request: RequestInit & { url: string }) {
    let currentError = error;
    for (const interceptor of this.errorInterceptors) {
      currentError = await interceptor(currentError, request);
    }
    return currentError;
  }
}

// Global interceptor manager
export const interceptors = new InterceptorManager();

// Built-in interceptors

// Auth token interceptor
export const authInterceptor: RequestInterceptor = (config) => {
  let token: string | null = null;

  try {
    token = localStorage.getItem('auth_token');
  } catch {
    // localStorage not available (SSR, test environment, browser restrictions)
  }

  if (token) {
    return {
      ...config,
      headers: {
        ...config.headers,
        Authorization: `Bearer ${token}`,
      },
    };
  }

  return config;
};

// Metrics admin token interceptor
export const metricsAdminInterceptor: RequestInterceptor = (config) => {
  const token = getMetricsAdminToken();

  if (token) {
    return {
      ...config,
      headers: {
        ...config.headers,
        'X-Admin-Token': token,
      },
    };
  }

  return config;
};

// CSRF token interceptor
export const csrfInterceptor: RequestInterceptor = (config) => {
  const csrfToken =
    typeof window !== 'undefined'
      ? document.querySelector<HTMLMetaElement>('meta[name="csrf-token"]')?.content
      : null;

  if (csrfToken && ['POST', 'PUT', 'PATCH', 'DELETE'].includes(config.method || '')) {
    return {
      ...config,
      headers: {
        ...config.headers,
        'X-CSRF-Token': csrfToken,
      },
    };
  }

  return config;
};

// Request ID interceptor
export const requestIdInterceptor: RequestInterceptor = (config) => {
  const requestId = `${Date.now()}-${Math.random().toString(36).substr(2, 9)}`;

  return {
    ...config,
    headers: {
      ...config.headers,
      'X-Request-ID': requestId,
    },
  };
};

// Response timing interceptor
export const timingInterceptor: ResponseInterceptor = async (response, request) => {
  const timing = response.headers.get('X-Response-Time');

  if (timing && process.env.NODE_ENV === 'development') {
    console.log(`[API] ${request.method} ${request.url} - ${timing}ms`);
  }

  return response;
};

// Retry-After interceptor for rate limiting
export const retryAfterInterceptor: ErrorInterceptor = async (error) => {
  if (error instanceof Error && error.message.includes('429')) {
    // Extract retry-after header if available
    const retryAfter = error.message.match(/Retry-After: (\d+)/)?.[1];

    if (retryAfter) {
      console.warn(`[API] Rate limited. Retry after ${retryAfter} seconds`);
      // Could implement automatic retry here
    }
  }

  return error;
};

// Response caching interceptor
const responseCache = new Map<string, { data: unknown; timestamp: number }>();
const CACHE_DURATION = 5 * 60 * 1000; // 5 minutes

export const cacheInterceptor: ResponseInterceptor = async (response, request) => {
  if (request.method === 'GET' && response.ok) {
    const cacheKey = request.url;
    const clonedResponse = response.clone();
    const data = await clonedResponse.json();

    responseCache.set(cacheKey, {
      data,
      timestamp: Date.now(),
    });

    // Clean old cache entries
    for (const [key, value] of responseCache.entries()) {
      if (Date.now() - value.timestamp > CACHE_DURATION) {
        responseCache.delete(key);
      }
    }
  }

  return response;
};

// Analytics interceptor
export const analyticsInterceptor: ResponseInterceptor = async (response, request) => {
  if (
    typeof window !== 'undefined' &&
    (window as { analytics?: { track: (event: string, data: unknown) => void } }).analytics
  ) {
    (window as { analytics?: { track: (event: string, data: unknown) => void } }).analytics?.track(
      'API Call',
      {
        method: request.method,
        url: request.url,
        status: response.status,
        success: response.ok,
      }
    );
  }

  return response;
};

// Default interceptor setup
export function setupDefaultInterceptors() {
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
