import { redirectToLogin, refreshSession, shouldAttemptRefresh } from './auth-session';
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

function combineSignals(
  ...signals: Array<AbortSignal | null | undefined>
): AbortSignal | undefined {
  const availableSignals = signals.filter(
    (signal): signal is AbortSignal => signal !== null && signal !== undefined
  );
  if (availableSignals.length === 0) return undefined;
  if (availableSignals.length === 1) return availableSignals[0];
  return AbortSignal.any(availableSignals);
}

/** A downloaded file and the name the server asked it be saved under. */
export interface BlobDownload {
  blob: Blob;
  /** The `Content-Disposition` filename, or null when the header carries none. */
  filename: string | null;
}

export type ConditionalGetResult<T> =
  | { notModified: true; etag: string | null }
  | { notModified: false; data: T; etag: string | null };

/**
 * The filename a `Content-Disposition` header names, or null.
 *
 * `filename*` (RFC 5987) is read first because it is the encoded form a server sends when
 * the name is not plain ASCII, and it takes precedence over `filename` when both are
 * present. A path separator in either is dropped: the value names a file to save, and a
 * server should not get to choose a directory.
 */
export function filenameFromContentDisposition(header: string | null): string | null {
  if (!header) return null;
  const extended = /filename\*=(?:UTF-8'[^']*')?([^;]+)/i.exec(header);
  const plain = /filename="([^"]*)"|filename=([^;]+)/i.exec(header);
  const raw = extended?.[1] ?? plain?.[1] ?? plain?.[2];
  if (raw === undefined) return null;

  let value = raw.trim();
  if (extended) {
    try {
      value = decodeURIComponent(value);
    } catch {
      // A malformed percent-escape is not worth failing a download over: the raw value
      // still names the file well enough to save it.
    }
  }
  const name = value.split(/[/\\]/).pop()?.trim();
  return name ? name : null;
}

function abortError(signal: AbortSignal): Error {
  return signal.reason instanceof Error
    ? signal.reason
    : new DOMException('Request aborted', 'AbortError');
}

function waitForRetry(delay: number, signal?: AbortSignal): Promise<void> {
  if (signal?.aborted) return Promise.reject(abortError(signal));
  return new Promise((resolve, reject) => {
    const timeoutId = setTimeout(() => {
      signal?.removeEventListener('abort', handleAbort);
      resolve();
    }, delay);
    const handleAbort = () => {
      clearTimeout(timeoutId);
      reject(signal ? abortError(signal) : new DOMException('Request aborted', 'AbortError'));
    };
    signal?.addEventListener('abort', handleAbort, { once: true });
  });
}

class APIClient {
  private baseURL: string;
  private defaultHeaders: HeadersInit;
  private defaultTimeout: number;
  private activeWorkspaceId: string | null = null;
  private workspaceRequests = new Map<string, Set<AbortController>>();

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

  cancelWorkspaceRequests(workspaceId: string): void {
    const controllers = this.workspaceRequests.get(workspaceId);
    if (!controllers) return;
    for (const controller of controllers) {
      controller.abort(new DOMException('Workspace changed', 'AbortError'));
    }
    this.workspaceRequests.delete(workspaceId);
  }

  private trackWorkspaceRequest(
    workspaceId: string | null,
    controller: AbortController
  ): () => void {
    if (!workspaceId) return () => undefined;
    const controllers = this.workspaceRequests.get(workspaceId) ?? new Set();
    controllers.add(controller);
    this.workspaceRequests.set(workspaceId, controllers);
    return () => {
      controllers.delete(controller);
      if (controllers.size === 0 && this.workspaceRequests.get(workspaceId) === controllers) {
        this.workspaceRequests.delete(workspaceId);
      }
    };
  }

  private buildURL(
    endpoint: string,
    params?: Record<
      string,
      string | number | boolean | readonly (string | number | boolean)[] | undefined
    >
  ): string {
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
          const values = Array.isArray(value) ? value : [value];
          for (const item of values) {
            url.searchParams.append(key, String(item));
          }
        }
      }
    }

    return url.toString();
  }

  private createTimeoutPromise(timeout: number): {
    promise: Promise<never>;
    controller: AbortController;
    cancel: () => void;
  } {
    const controller = new AbortController();
    let timeoutId: ReturnType<typeof setTimeout>;
    const promise = new Promise<never>((_, reject) => {
      timeoutId = setTimeout(() => {
        const error = new TimeoutError(`Request timed out after ${timeout}ms`, timeout);
        // Fetch rejects with the signal reason, so both race branches must receive this error.
        controller.abort(error);
        reject(error);
      }, timeout);
    });

    return {
      promise,
      controller,
      cancel: () => clearTimeout(timeoutId),
    };
  }

  private async attemptRequest(
    url: string,
    config: RequestInit,
    timeout: number
  ): Promise<Response> {
    const {
      promise: timeoutPromise,
      controller,
      cancel: cancelTimeout,
    } = this.createTimeoutPromise(timeout);

    const interceptedConfig = await interceptors.applyRequestInterceptors({
      ...config,
      url,
    });

    try {
      const response = await Promise.race([
        fetch(interceptedConfig.url, {
          ...interceptedConfig,
          signal: combineSignals(controller.signal, interceptedConfig.signal),
          headers: mergeHeaders(this.defaultHeaders, interceptedConfig.headers),
        }),
        timeoutPromise,
      ]);

      const interceptedResponse = await interceptors.applyResponseInterceptors(
        response,
        interceptedConfig
      );

      if (!interceptedResponse.ok && interceptedResponse.status !== 304) {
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
    } finally {
      cancelTimeout();
    }
  }

  /**
   * One attempt, plus a single refresh-and-retry when the session cookie has expired.
   *
   * Lives here rather than in an error interceptor because the interceptor manager can
   * only transform an error, not re-issue the request. A 401 on a refreshable endpoint
   * triggers one shared `refreshSession()`; success retries the original request once,
   * and a 401 on that retry — or a refused refresh — sends the browser to /login. The
   * retry is not counted against `retry.times`: the default `shouldRetry` already
   * declines 401, so this is the only actor that ever re-sends after one.
   */
  private async attemptWithSessionRefresh(
    url: string,
    config: RequestInit,
    timeout: number
  ): Promise<Response> {
    try {
      return await this.attemptRequest(url, config, timeout);
    } catch (error) {
      if (!(error instanceof APIError) || error.status !== 401 || !shouldAttemptRefresh(url)) {
        throw error;
      }
      if (!(await refreshSession())) {
        redirectToLogin();
        throw error;
      }
      try {
        return await this.attemptRequest(url, config, timeout);
      } catch (retryError) {
        if (retryError instanceof APIError && retryError.status === 401) {
          redirectToLogin();
        }
        throw retryError;
      }
    }
  }

  /**
   * Run one request through the retry loop and hand the response to `readBody`.
   *
   * `readBody` runs inside the loop, not after it, so the workspace-request tracking still
   * covers the read. Note what that does NOT buy: the retry classification happens inside
   * `attemptRequest`, so a connection drop during the body read arrives here as a bare
   * `TypeError` that the default `shouldRetry` declines.
   *
   * The config is schema-free by type. `send` spreads whatever it does not destructure
   * straight into `fetch`, and a response schema is not a fetch option.
   */
  private async send<T>(
    endpoint: string,
    config: Omit<RequestConfig, 'schema'>,
    readBody: (response: Response) => Promise<T>
  ): Promise<T> {
    const {
      params,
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
    const workspaceController = new AbortController();
    const requestSignal = combineSignals(fetchConfig.signal, workspaceController.signal);
    capturedConfig.signal = requestSignal;
    const stopTracking = this.trackWorkspaceRequest(capturedWorkspaceId, workspaceController);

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

    try {
      for (let attempt = 0; attempt < times; attempt++) {
        try {
          if (attempt > 0) {
            const backoffDelay = delay * 2 ** (attempt - 1);
            const jitter = Math.random() * 0.3 * backoffDelay;
            await waitForRetry(backoffDelay + jitter, requestSignal);
          }

          const response = await this.attemptWithSessionRefresh(url, capturedConfig, timeout);

          return await readBody(response);
        } catch (error) {
          lastError = error;
          if (!shouldRetry(error, attempt + 1)) {
            throw error;
          }
        }
      }

      throw lastError;
    } finally {
      stopTracking();
    }
  }

  async request<T = unknown>(endpoint: string, config: RequestConfig = {}): Promise<T> {
    // Split out here rather than inside `send`: a response schema describes the JSON body
    // this reader parses, and it is not a fetch option, so it must not reach `fetch`.
    const { schema, ...rest } = config;
    return this.send<T>(endpoint, rest, async (response) => {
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
    });
  }

  /**
   * GET a file, with the workspace header and abort tracking every other request gets.
   *
   * Separate from `request` because a bundle is streamed and may be large: reading it as
   * text to hand a string to a schema would buffer the whole archive for nothing, and no
   * response schema could describe it anyway. The filename comes off
   * `Content-Disposition`, which the export route sets (`runs.py:1467-1469`).
   *
   * The caller owns emptiness: a zero-byte 2xx is returned as such, because what counts as
   * a degenerate body depends on what was asked for.
   */
  async getBlob(
    endpoint: string,
    // No `schema`: there is no JSON body for one to describe.
    config: Omit<RequestConfig, 'schema'> = {}
  ): Promise<BlobDownload> {
    return this.send<BlobDownload>(endpoint, { ...config, method: 'GET' }, async (response) => ({
      blob: await response.blob(),
      filename: filenameFromContentDisposition(response.headers.get('content-disposition')),
    }));
  }

  get<T = unknown>(endpoint: string, config?: RequestConfig): Promise<T> {
    return this.request<T>(endpoint, { ...config, method: 'GET' });
  }

  /** GET JSON while preserving a server-side 304 as a typed no-change result. */
  async getConditional<T = unknown>(
    endpoint: string,
    config: RequestConfig = {}
  ): Promise<ConditionalGetResult<T>> {
    const { schema, ...rest } = config;
    return this.send<ConditionalGetResult<T>>(
      endpoint,
      { ...rest, method: 'GET' },
      async (response) => {
        const etag = response.headers.get('etag');
        if (response.status === 304) return { notModified: true, etag };
        const contentType = response.headers.get('content-type');
        const data: unknown = contentType?.includes('application/json')
          ? await response.json()
          : await response.text();
        if (schema) {
          try {
            return { notModified: false, data: schema.parse(data) as T, etag };
          } catch (error) {
            throw new ValidationError('Response validation failed', error);
          }
        }
        return { notModified: false, data: data as T, etag };
      }
    );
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
