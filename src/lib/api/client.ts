import { APIError, NetworkError, ValidationError, TimeoutError } from './errors';
import { RequestConfig } from './types';
import { interceptors } from './interceptors';

class APIClient {
  private baseURL: string;
  private defaultHeaders: HeadersInit;
  private defaultTimeout: number;

  constructor(baseURL?: string, defaultTimeout: number = 30000) {
    this.baseURL = baseURL || process.env.NEXT_PUBLIC_API_URL || '/api';
    this.defaultTimeout = defaultTimeout;
    this.defaultHeaders = {
      'Content-Type': 'application/json',
    };
  }

  private buildURL(endpoint: string, params?: Record<string, string | number | boolean>): string {
    // Use a base URL that works in both browser and Node environments
    const baseUrl = this.baseURL.startsWith('http') 
      ? this.baseURL 
      : typeof window !== 'undefined' 
        ? `${window.location.origin}${this.baseURL}`
        : `http://localhost:3000${this.baseURL}`;
    
    const url = new URL(`${baseUrl}${endpoint}`);
    
    if (params) {
      Object.entries(params).forEach(([key, value]) => {
        if (value !== undefined && value !== null) {
          url.searchParams.append(key, String(value));
        }
      });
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
    
    // Apply request interceptors
    const interceptedConfig = await interceptors.applyRequestInterceptors({
      ...config,
      url,
    });
    
    try {
      const response = await Promise.race([
        fetch(interceptedConfig.url, {
          ...interceptedConfig,
          signal: controller.signal,
          headers: {
            ...this.defaultHeaders,
            ...interceptedConfig.headers,
          },
        }),
        timeoutPromise,
      ]);
      
      // Apply response interceptors
      const interceptedResponse = await interceptors.applyResponseInterceptors(
        response,
        interceptedConfig
      );
      
      if (!interceptedResponse.ok) {
        let body: unknown;
        const contentType = interceptedResponse.headers.get('content-type');
        
        if (contentType?.includes('application/json')) {
          body = await interceptedResponse.json();
        } else {
          body = await interceptedResponse.text();
        }
        
        throw new APIError(interceptedResponse.status, interceptedResponse.statusText, body);
      }
      
      return interceptedResponse;
    } catch (error) {
      // Apply error interceptors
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

  async request<T = unknown>(
    endpoint: string,
    config: RequestConfig = {}
  ): Promise<T> {
    const { 
      params, 
      schema, 
      timeout = this.defaultTimeout,
      retry = {}, 
      ...fetchConfig 
    } = config;
    
    const url = this.buildURL(endpoint, params);
    
    const {
      times = 3,
      delay = 1000,
      shouldRetry = (error, attempt) => {
        if (error instanceof APIError) {
          // Retry on server errors (5xx) and rate limiting (429)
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
          // Exponential backoff with jitter
          const backoffDelay = delay * Math.pow(2, attempt - 1);
          const jitter = Math.random() * 0.3 * backoffDelay;
          await new Promise(resolve => setTimeout(resolve, backoffDelay + jitter));
        }
        
        const response = await this.attemptRequest(url, fetchConfig, timeout);
        
        // Handle empty responses
        const contentLength = response.headers.get('content-length');
        const contentType = response.headers.get('content-type');
        
        if (contentLength === '0' || response.status === 204) {
          return null as T;
        }
        
        let data: unknown;
        if (contentType?.includes('application/json')) {
          data = await response.json();
        } else {
          data = await response.text();
        }
        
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

  // Convenience methods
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

  // File upload support
  async upload<T = unknown>(
    endpoint: string,
    formData: FormData,
    config?: RequestConfig
  ): Promise<T> {
    const { headers = {}, ...restConfig } = config || {};
    
    // Remove Content-Type to let browser set it with boundary for multipart
    const headersRecord = headers as Record<string, string>;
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

// Create singleton instance
export const apiClient = new APIClient();

// Export for testing or custom instances
export { APIClient };