import type { ClientPathsWithMethod } from 'openapi-fetch';
import type { SuccessResponse } from 'openapi-typescript-helpers';
import { onTestFinished, vi } from 'vitest';
import type { paths } from '@/lib/api/generated/openapi';
import { jsonResponse } from './json-response';

type Method = 'get' | 'post' | 'put' | 'patch' | 'delete';
type Route<M extends Method> = ClientPathsWithMethod<import('openapi-fetch').Client<paths>, M>;
type Body<M extends Method, P extends Route<M>> = paths[P][M] extends {
  responses: infer Responses extends Record<string | number, unknown>;
}
  ? SuccessResponse<Responses>
  : never;

export interface RecordedRequest {
  method: Method;
  path: string;
  /** The values of the `{name}` segments in the matched route. */
  pathParams: Record<string, string>;
  query: URLSearchParams;
  headers: Headers;
  /** The parsed JSON body, the FormData sent, or null. */
  body: unknown;
  signal: AbortSignal | null;
}

type Answer<T> = T | Response | Promise<T | Response>;
/** A JSON body, a `Response`, a promise of either, or a function of the request. */
export type Reply<T> = Answer<T> | ((request: RecordedRequest) => Answer<T>);

// JSON holds no function, so a function is always a responder.
function isResponder<T>(reply: Reply<T>): reply is (request: RecordedRequest) => Answer<T> {
  return typeof reply === 'function';
}

interface StubbedRoute {
  method: Method;
  match: (path: string) => Record<string, string> | null;
  reply: (request: RecordedRequest) => unknown;
}

function pathMatcher(pattern: string | RegExp): StubbedRoute['match'] {
  if (pattern instanceof RegExp) return (path) => (pattern.exec(path) ? {} : null);
  const names = [...pattern.matchAll(/\{(\w+)\}/g)].map(([, name]) => name);
  const source = pattern
    .split(/\{\w+\}/)
    .map((literal) => literal.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))
    .join('([^/]+)');
  const expression = new RegExp(`^${source}$`);
  return (path) => {
    const values = expression.exec(path)?.slice(1);
    return values
      ? Object.fromEntries(names.map((name, index) => [name, decodeURIComponent(values[index])]))
      : null;
  };
}

/** An answer the test settles by hand, for loading states and out-of-order responses. */
export function deferredReply<T>() {
  return Promise.withResolvers<T | Response>();
}

/**
 * A response whose headers have arrived and whose JSON body the test settles by hand. An abort
 * no longer stops it, so it delivers a success the caller has already given up on.
 */
export function deferredBody<T>() {
  const { promise, resolve } = Promise.withResolvers<T>();
  const stream = new ReadableStream<Uint8Array>({
    async start(controller) {
      controller.enqueue(new TextEncoder().encode(JSON.stringify(await promise)));
      controller.close();
    },
  });
  const response = new Response(stream, { headers: { 'Content-Type': 'application/json' } });
  return { response, resolve };
}

/** Gives each reply once, in order, then repeats the last. */
export function inTurn<T>(...replies: [Reply<T>, ...Reply<T>[]]) {
  let turn = 0;
  return (request: RecordedRequest): Answer<T> => {
    const reply = replies[Math.min(turn++, replies.length - 1)];
    return isResponder(reply) ? reply(request) : reply;
  };
}

/** The API's refusal envelope: `{ detail: { code, message, ...fields } }`. */
export function refusal(
  status: number,
  detail: string | { code: string; message?: string; [field: string]: unknown }
): Response {
  return jsonResponse({ detail }, { status });
}

function parseBody(body: RequestInit['body']): unknown {
  return typeof body === 'string' ? JSON.parse(body) : (body ?? null);
}

function rejectOnAbort(signal: AbortSignal | null): Promise<never> {
  return new Promise((_, reject) => {
    if (!signal) return;
    const abort = () => reject(signal.reason);
    if (signal.aborted) abort();
    else signal.addEventListener('abort', abort, { once: true });
  });
}

/**
 * Answers `fetch`, so a test runs the real endpoint modules, client, schemas and queries.
 * The latest registration of a route answers it; a request with no route rejects by name.
 */
export function createApiFetchStub() {
  const routes: StubbedRoute[] = [];
  const requests: RecordedRequest[] = [];

  function on<M extends Method, P extends Route<M>>(
    method: M,
    path: P,
    reply: Reply<Body<NoInfer<M>, NoInfer<P>>>
  ): void;
  function on(method: Method, path: RegExp, reply: Reply<unknown>): void;
  function on(method: Method, path: string | RegExp, reply: Reply<unknown>): void {
    routes.unshift({
      method,
      match: pathMatcher(path),
      reply: isResponder(reply) ? reply : () => reply,
    });
  }

  function requestsTo<M extends Method>(method: M, path: Route<M> | RegExp): RecordedRequest[] {
    const match = pathMatcher(path);
    return requests.filter((request) => request.method === method && match(request.path));
  }

  function lastRequest<M extends Method>(method: M, path: Route<M> | RegExp): RecordedRequest {
    const request = requestsTo(method, path).at(-1);
    if (!request) throw new Error(`No ${method.toUpperCase()} ${path} was sent.`);
    return request;
  }

  async function fetchStub(input: RequestInfo | URL, init: RequestInit = {}): Promise<Response> {
    const source = input instanceof Request ? input : null;
    const url = new URL(source?.url ?? String(input), 'http://localhost');
    const method = (init.method ?? source?.method ?? 'GET').toLowerCase() as Method;
    const request: RecordedRequest = {
      method,
      path: url.pathname,
      pathParams: {},
      query: url.searchParams,
      headers: new Headers(init.headers ?? source?.headers),
      body: parseBody(init.body ?? (source?.body ? await source.clone().text() : null)),
      signal: init.signal ?? source?.signal ?? null,
    };
    requests.push(request);
    for (const route of routes) {
      const pathParams = route.method === method ? route.match(url.pathname) : null;
      if (!pathParams) continue;
      request.pathParams = pathParams;
      // An aborted request never reaches the server, so it must not use up a reply.
      if (request.signal?.aborted) throw request.signal.reason;
      const answer = await Promise.race([route.reply(request), rejectOnAbort(request.signal)]);
      if (answer instanceof Response) return answer.clone();
      return answer === undefined || answer === null
        ? new Response(null, { status: 204 })
        : jsonResponse(answer);
    }
    throw new Error(`No stubbed reply for ${method.toUpperCase()} ${url.pathname}${url.search}`);
  }

  return { fetch: fetchStub, on, requests, requestsTo, lastRequest };
}

export type ApiFetchStub = ReturnType<typeof createApiFetchStub>;

/** Installs a fresh stub on `global.fetch` until the running test finishes. */
export function stubApiFetch(): ApiFetchStub {
  const stub = createApiFetchStub();
  // `mockReset` clears the calls and restores the setup file's rejection of unexpected requests.
  const mock = vi.mocked(global.fetch).mockReset().mockImplementation(stub.fetch);
  onTestFinished(() => void mock.mockReset());
  return stub;
}
