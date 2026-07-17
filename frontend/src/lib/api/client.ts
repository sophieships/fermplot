import { APIError, NetworkError, TimeoutError, ValidationError } from './errors';
import { interceptors } from './interceptors';
import type { RequestConfig } from './types';

function mergeHeaders(...sources: Array<HeadersInit | undefined>): Headers {
  const merged = new Headers();
  for (const source of sources) {
    if (!source) continue;
    new Headers(source).forEach((value, name) => {
      merged.set(name, value);
    });
  }
  return merged;
}

class APIClient {
  private baseURL: string;
  private defaultHeaders: HeadersInit;
  private defaultTimeout: number;
  private activeWorkspaceId: string | null = null;

  constructor(baseURL?: string, defaultTimeout: number = 30000) {
    this.baseURL = baseURL || process.env.NEXT_PUBLIC_API_URL || '/api';
    this.defaultTimeout = defaultTimeout;
    this.defaultHeaders = { 'Content-Type': 'application/json' };
  }

  setActiveWorkspace(workspaceId: string | null): void {
    this.activeWorkspaceId = workspaceId;
  }

  getActiveWorkspace(): string | null {
    return this.activeWorkspaceId;
  }

  private buildURL(endpoint: string, params?: Record<string, string | number | boolean>): string {
    let baseUrl: string;
    if (this.baseURL.startsWith('http')) {
      baseUrl = this.baseURL;
    } else if (typeof window !== 'undefined') {
      baseUrl = `${window.location.origin}${this.baseURL}`;
    } else {
      baseUrl = `http://localhost:3100${this.baseURL}`;
    }

    const url = new URL(`${baseUrl}${endpoint}`);

    if (params) {
      for (const [key, value] of Object.entries(params)) {
        if (value !== undefined && value !== null) {
          url.searchParams.append(key, String(value));
        }
      }
    }

    return url.toString();
  }

  private createTimeoutPromise(timeout: number): {
    promise: Promise<never>;
    controller: AbortController;
  } {
    const controller = new AbortController();
    const promise = new Promise<never>((_, reject) => {
      setTimeout(() => {
        controller.abort();
        reject(new TimeoutError(`Request timed out after ${timeout}ms`, timeout));
      }, timeout);
    });

    return { promise, controller };
  }

  private async attemptRequest(
    url: string,
    config: RequestInit,
    timeout: number
  ): Promise<Response> {
    const { promise: timeoutPromise, controller } = this.createTimeoutPromise(timeout);

    const interceptedConfig = await interceptors.applyRequestInterceptors({
      ...config,
      url,
    });

    try {
      const response = await Promise.race([
        fetch(interceptedConfig.url, {
          ...interceptedConfig,
          signal: controller.signal,
          headers: mergeHeaders(this.defaultHeaders, interceptedConfig.headers),
        }),
        timeoutPromise,
      ]);

      const interceptedResponse = await interceptors.applyResponseInterceptors(
        response,
        interceptedConfig
      );

      if (!interceptedResponse.ok) {
        const contentType = interceptedResponse.headers.get('content-type');
        const body = contentType?.includes('application/json')
          ? await interceptedResponse.json()
          : await interceptedResponse.text();

        throw new APIError(interceptedResponse.status, interceptedResponse.statusText, body);
      }

      return interceptedResponse;
    } catch (error) {
      const interceptedError = await interceptors.applyErrorInterceptors(
        error as Error,
        interceptedConfig
      );

      if (interceptedError instanceof APIError || interceptedError instanceof TimeoutError) {
        throw interceptedError;
      }

      if (interceptedError instanceof TypeError && interceptedError.message.includes('fetch')) {
        throw new NetworkError('Network request failed', interceptedError);
      }

      throw interceptedError;
    }
  }

  async request<T = unknown>(endpoint: string, config: RequestConfig = {}): Promise<T> {
    const {
      params,
      schema,
      timeout = this.defaultTimeout,
      retry = {},
      workspaceId,
      ...fetchConfig
    } = config;
    const url = this.buildURL(endpoint, params);
    const capturedWorkspaceId = workspaceId === undefined ? this.activeWorkspaceId : workspaceId;
    const requestHeaders = new Headers(fetchConfig.headers);
    if (capturedWorkspaceId) {
      requestHeaders.set('X-Workspace-ID', capturedWorkspaceId);
    } else {
      requestHeaders.delete('X-Workspace-ID');
    }
    const capturedConfig = {
      ...fetchConfig,
      headers: requestHeaders,
    };

    const {
      times = 3,
      delay = 1000,
      shouldRetry = (error, attempt) => {
        if (error instanceof APIError) {
          return (error.status >= 500 || error.status === 429) && attempt < times;
        }
        if (error instanceof NetworkError || error instanceof TimeoutError) {
          return attempt < times;
        }
        return false;
      },
    } = retry;

    let lastError: unknown;

    for (let attempt = 0; attempt < times; attempt++) {
      try {
        if (attempt > 0) {
          const backoffDelay = delay * 2 ** (attempt - 1);
          const jitter = Math.random() * 0.3 * backoffDelay;
          await new Promise((resolve) => setTimeout(resolve, backoffDelay + jitter));
        }

        const response = await this.attemptRequest(url, capturedConfig, timeout);

        const contentLength = response.headers.get('content-length');
        if (contentLength === '0' || response.status === 204) {
          return null as T;
        }

        const contentType = response.headers.get('content-type');
        const data: unknown = contentType?.includes('application/json')
          ? await response.json()
          : await response.text();

        if (schema) {
          try {
            return schema.parse(data) as T;
          } catch (error) {
            throw new ValidationError('Response validation failed', error);
          }
        }

        return data as T;
      } catch (error) {
        lastError = error;
        if (!shouldRetry(error, attempt + 1)) {
          throw error;
        }
      }
    }

    throw lastError;
  }

  get<T = unknown>(endpoint: string, config?: RequestConfig): Promise<T> {
    return this.request<T>(endpoint, { ...config, method: 'GET' });
  }

  post<T = unknown>(endpoint: string, body?: unknown, config?: RequestConfig): Promise<T> {
    return this.request<T>(endpoint, {
      ...config,
      method: 'POST',
      body: body ? JSON.stringify(body) : undefined,
    });
  }

  put<T = unknown>(endpoint: string, body?: unknown, config?: RequestConfig): Promise<T> {
    return this.request<T>(endpoint, {
      ...config,
      method: 'PUT',
      body: body ? JSON.stringify(body) : undefined,
    });
  }

  patch<T = unknown>(endpoint: string, body?: unknown, config?: RequestConfig): Promise<T> {
    return this.request<T>(endpoint, {
      ...config,
      method: 'PATCH',
      body: body ? JSON.stringify(body) : undefined,
    });
  }

  delete<T = unknown>(endpoint: string, config?: RequestConfig): Promise<T> {
    return this.request<T>(endpoint, { ...config, method: 'DELETE' });
  }

  async upload<T = unknown>(
    endpoint: string,
    formData: FormData,
    config?: RequestConfig
  ): Promise<T> {
    const { headers = {}, ...restConfig } = config || {};
    const headersRecord = headers as Record<string, string>;

    // Remove Content-Type to let browser set it with boundary for multipart
    const headersWithoutContentType = Object.fromEntries(
      Object.entries(headersRecord).filter(([key]) => key !== 'Content-Type')
    );

    return this.request<T>(endpoint, {
      ...restConfig,
      method: 'POST',
      headers: headersWithoutContentType,
      body: formData,
    });
  }
}

export const apiClient = new APIClient();
export { APIClient };
