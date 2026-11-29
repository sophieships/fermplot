import { redirectToLogin, refreshSession, shouldAttemptRefresh } from './auth-session';
import { strongEntityTag } from './entity-tag';
import { APIError, NetworkError, TimeoutError, ValidationError } from './errors';
import { interceptors } from './interceptors';
import type { RequestConfig } from './types';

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

export interface BlobDownload {
  blob: Blob;
  filename: string | null;
}

export type ConditionalGetResult<T> =
  | { notModified: true; etag: string | null }
  | { notModified: false; data: T; etag: string | null };

type TransportConfig = Omit<RequestConfig, 'params' | 'schema'>;
type ReadHttpError = (response: Response) => Promise<APIError>;

async function readHttpError(response: Response): Promise<APIError> {
  const contentType = response.headers.get('content-type');
  const body: unknown = contentType?.includes('application/json')
    ? await response.json()
    : await response.text();
  return new APIError(response.status, response.statusText, body);
}

/**
 * `filename*` (RFC 5987) takes precedence over `filename` when both are present. Path
 * separators are dropped: a server must not get to choose a directory.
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
      // `decodeURIComponent` is the only percent-decoder that does not lose data, and it throws
      // on a malformed escape. The raw name is a better download than no download.
      // eslint-disable-next-line fermplot/no-swallowed-errors -- a cosmetic filename, not a failed read
    } catch {}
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
  private defaultTimeout: number;
  private activeWorkspaceId: string | null = null;
  private workspaceRequests = new Map<string, Set<AbortController>>();

  constructor(baseURL?: string, defaultTimeout: number = 30000) {
    this.baseURL = baseURL || process.env.NEXT_PUBLIC_API_URL || '/api';
    this.defaultTimeout = defaultTimeout;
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

  url(endpoint: string, params?: RequestConfig['params']): string {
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
    timeout: number,
    responseError: ReadHttpError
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
        }).catch((error: unknown) => {
          // Fetch rejects with a TypeError only when no response arrived; its message
          // differs per engine (WebKit says "Load failed").
          throw error instanceof TypeError
            ? new NetworkError('Network request failed', error)
            : error;
        }),
        timeoutPromise,
      ]);

      const interceptedResponse = await interceptors.applyResponseInterceptors(
        response,
        interceptedConfig
      );

      if (!interceptedResponse.ok && interceptedResponse.status !== 304) {
        throw await responseError(interceptedResponse);
      }

      return interceptedResponse;
    } catch (error) {
      throw await interceptors.applyErrorInterceptors(error as Error, interceptedConfig);
    } finally {
      cancelTimeout();
    }
  }

  /**
   * One attempt plus a single refresh-and-retry on 401. Lives here, not in an error
   * interceptor: the interceptor manager can only transform an error, not re-issue the request.
   */
  private async attemptWithSessionRefresh(
    url: string,
    config: RequestInit,
    timeout: number,
    responseError: ReadHttpError
  ): Promise<Response> {
    try {
      return await this.attemptRequest(url, config, timeout, responseError);
    } catch (error) {
      if (!(error instanceof APIError) || error.status !== 401 || !shouldAttemptRefresh(url)) {
        throw error;
      }
      if (!(await refreshSession())) {
        redirectToLogin();
        throw error;
      }
      try {
        return await this.attemptRequest(url, config, timeout, responseError);
      } catch (retryError) {
        if (retryError instanceof APIError && retryError.status === 401) {
          redirectToLogin();
        }
        throw retryError;
      }
    }
  }

  private async withWorkspaceRequest<T>(
    { workspaceId = this.activeWorkspaceId, signal }: TransportConfig,
    run: (workspaceId: string | null, signal: AbortSignal | undefined) => Promise<T>
  ): Promise<T> {
    const controller = new AbortController();
    const stopTracking = this.trackWorkspaceRequest(workspaceId, controller);
    try {
      return await run(workspaceId, combineSignals(signal, controller.signal));
    } finally {
      stopTracking();
    }
  }

  private async send<T>(
    url: string,
    { timeout = this.defaultTimeout, retry = {}, workspaceId, ...fetchConfig }: TransportConfig,
    readBody: (response: Response) => T | Promise<T>,
    responseError = readHttpError
  ): Promise<T> {
    const requestHeaders = new Headers(fetchConfig.headers);
    if (workspaceId) {
      requestHeaders.set('X-Workspace-ID', workspaceId);
    } else {
      requestHeaders.delete('X-Workspace-ID');
    }
    const capturedConfig = {
      ...fetchConfig,
      headers: requestHeaders,
    };

    // Resending a write the server may already have applied duplicates it. Only reads and
    // writes the server deduplicates by `Idempotency-Key` can be sent again safely.
    const method = (capturedConfig.method ?? 'GET').toUpperCase();
    const replayable =
      method === 'GET' || method === 'HEAD' || requestHeaders.has('Idempotency-Key');

    const {
      times = 1,
      delay = 1000,
      shouldRetry = (error, attempt) => {
        if (!replayable) {
          return false;
        }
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
          await waitForRetry(backoffDelay + jitter, capturedConfig.signal ?? undefined);
        }
        const response = await this.attemptWithSessionRefresh(
          url,
          capturedConfig,
          timeout,
          responseError
        );
        return await readBody(response);
      } catch (error) {
        lastError = error;
        if (!shouldRetry(error, attempt + 1)) {
          throw error;
        }
      }
    }
    throw lastError;
  }

  private sendEndpoint<T>(
    endpoint: string,
    { params, ...config }: Omit<RequestConfig, 'schema'>,
    readBody: (response: Response) => Promise<T>
  ): Promise<T> {
    return this.withWorkspaceRequest(config, (workspaceId, signal) =>
      this.send(this.url(endpoint, params), { ...config, workspaceId, signal }, readBody)
    );
  }

  withFetch<T>(
    config: TransportConfig,
    run: (fetch: (url: string, init: RequestInit) => Promise<Response>) => Promise<T>
  ): Promise<T> {
    return this.withWorkspaceRequest(config, (workspaceId, signal) =>
      run(async (url, init) => {
        let httpError: APIError | undefined;
        try {
          return await this.send(
            url,
            { ...init, timeout: config.timeout, retry: config.retry, workspaceId, signal },
            (response) => response,
            async (response) => {
              httpError = await readHttpError(response);
              return httpError;
            }
          );
        } catch (error) {
          if (!httpError || error !== httpError) throw error;
          // The typed client parses error bodies as JSON. Keep text errors as strings.
          return new Response(JSON.stringify(httpError.body), {
            status: httpError.status,
            statusText: httpError.statusText,
          });
        }
      })
    );
  }

  async request<T = unknown>(endpoint: string, config: RequestConfig = {}): Promise<T> {
    const { schema, ...rest } = config;
    return this.sendEndpoint<T>(endpoint, rest, async (response) => {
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
   * GET a file with the workspace header and abort tracking. A zero-byte 2xx is returned as
   * such; the caller decides what counts as empty.
   */
  async getBlob(
    endpoint: string,
    config: Omit<RequestConfig, 'schema'> = {}
  ): Promise<BlobDownload> {
    return this.sendEndpoint<BlobDownload>(
      endpoint,
      { ...config, method: 'GET' },
      async (response) => ({
        blob: await response.blob(),
        filename: filenameFromContentDisposition(response.headers.get('content-disposition')),
      })
    );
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
    return this.sendEndpoint<ConditionalGetResult<T>>(
      endpoint,
      { ...rest, method: 'GET' },
      async (response) => {
        const etag = strongEntityTag(response.headers.get('etag'));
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

  /**
   * The Content-Type follows the body: a serialized JSON body declares itself, and a
   * FormData body leaves the header to the browser, which adds the multipart boundary.
   */
  private json<T>(
    endpoint: string,
    method: 'POST' | 'PUT' | 'PATCH',
    body: unknown,
    config?: RequestConfig
  ): Promise<T> {
    const headers = new Headers(config?.headers);
    if (body) headers.set('Content-Type', 'application/json');
    return this.request<T>(endpoint, {
      ...config,
      method,
      headers,
      body: body ? JSON.stringify(body) : undefined,
    });
  }

  post<T = unknown>(endpoint: string, body?: unknown, config?: RequestConfig): Promise<T> {
    return this.json<T>(endpoint, 'POST', body, config);
  }

  put<T = unknown>(endpoint: string, body?: unknown, config?: RequestConfig): Promise<T> {
    return this.json<T>(endpoint, 'PUT', body, config);
  }

  patch<T = unknown>(endpoint: string, body?: unknown, config?: RequestConfig): Promise<T> {
    return this.json<T>(endpoint, 'PATCH', body, config);
  }

  delete<T = unknown>(endpoint: string, config?: RequestConfig): Promise<T> {
    return this.request<T>(endpoint, { ...config, method: 'DELETE' });
  }

  upload<T = unknown>(endpoint: string, formData: FormData, config?: RequestConfig): Promise<T> {
    return this.request<T>(endpoint, { ...config, method: 'POST', body: formData });
  }
}

export const apiClient = new APIClient();
export { APIClient };
