import createClient, { type Client, defaultBodySerializer } from 'openapi-fetch';
import { apiClient, appendQueryParams, combineSignals, type ConditionalGetResult } from './client';
import type { paths } from './generated/openapi';
import type { RequestConfig } from './types';

// Fetch consumes a Request's body stream, so retries need the original serialized BodyInit.
class ReplayableRequest extends Request {
  constructor(
    input: RequestInfo | URL,
    readonly init: RequestInit = {}
  ) {
    super(input, init);
  }
}

type ResultData<T> = T extends { data: infer Data } ? Data : never;
type Operation<T> = (client: Client<paths>) => Promise<T>;
async function withClient<T>(
  run: Operation<unknown>,
  config: RequestConfig,
  send: (endpoint: string, config: RequestConfig) => Promise<T>
): Promise<T> {
  const { retry, timeout, workspaceId, params, schema, signal, headers, body, ...init } = config;
  let result: Promise<T> | undefined;
  await run(
    createClient<paths>({
      ...init,
      baseUrl: new URL(apiClient.url('')).origin,
      querySerializer: (query) => appendQueryParams(query).toString(),
      headers: new Headers(headers),
      bodySerializer: (value) => defaultBodySerializer(value),
      Request: ReplayableRequest,
      fetch: async (request) => {
        if (!(request instanceof ReplayableRequest))
          throw new TypeError('Expected a replayable request');
        const { pathname, search } = new URL(request.url);
        const requestHeaders = new Headers(request.init.headers);
        if (typeof request.init.body === 'string') {
          requestHeaders.set('Content-Type', 'application/json');
        }
        // The deployment base replaces the /api prefix in the snapshot.
        result = send(pathname.slice('/api'.length) + search, {
          ...request.init,
          headers: requestHeaders,
          body: request.init.body ?? body,
          signal: combineSignals(signal, request.init.signal),
          retry,
          timeout,
          workspaceId,
          params,
          schema,
        });
        await result;
        // The transport reads the body inside its retry loop. A 204 keeps the library from reading it again.
        return new Response(null, { status: 204 });
      },
    })
  );
  if (!result) throw new Error('OpenAPI operation did not use the transport');
  return result;
}

export function openapiRequest<T>(
  run: Operation<T>,
  config: RequestConfig = {}
): Promise<ResultData<T>> {
  return withClient(run, config, (endpoint, init) =>
    apiClient.request<ResultData<T>>(endpoint, init)
  );
}

export function openapiConditional<T>(
  run: Operation<T>,
  config: RequestConfig
): Promise<ConditionalGetResult<ResultData<T>>> {
  return withClient(run, config, (endpoint, init) =>
    apiClient.getConditional<ResultData<T>>(endpoint, init)
  );
}
