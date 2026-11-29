import createClient, { type Client } from 'openapi-fetch';
import { apiClient, type ConditionalGetResult } from './client';
import { strongEntityTag } from './entity-tag';
import { APIError } from './errors';
import type { paths } from './generated/openapi';
import type { RequestConfig } from './types';

// The retry loop needs the serialized BodyInit because Fetch consumes a Request's stream.
class ReplayableRequest extends Request {
  constructor(
    input: RequestInfo | URL,
    readonly init: RequestInit = {}
  ) {
    super(input, init);
  }
}

type Result =
  | { data: unknown; error?: never; response: Response }
  | { data?: never; error: unknown; response: Response };
type ResultData<T extends Result> = T extends { data: infer Data } ? Data : never;
type Operation<T extends Result> = (client: Client<paths>) => Promise<T>;
type OpenAPIConfig = Omit<RequestConfig, 'params' | 'schema' | 'body'>;

function withClient<T>(config: OpenAPIConfig, run: (client: Client<paths>) => Promise<T>) {
  const { retry, timeout, workspaceId, ...init } = config;
  return apiClient.withFetch({ retry, timeout, workspaceId, signal: init.signal }, (send) =>
    run(
      createClient<paths>({
        ...init,
        baseUrl: new URL(apiClient.url('')).origin,
        Request: ReplayableRequest,
        fetch: (request) => {
          if (!(request instanceof ReplayableRequest))
            throw new TypeError('Expected a replayable request');
          const { pathname, search } = new URL(request.url);
          // The deployment base replaces the /api prefix in the snapshot.
          return send(apiClient.url(pathname.slice('/api'.length) + search), request.init);
        },
      })
    )
  );
}

function unwrap<T extends Result>(result: T): ResultData<T> {
  if ('error' in result) {
    throw new APIError(result.response.status, result.response.statusText, result.error);
  }
  return result.data as ResultData<T>;
}

export function openapiRequest<T extends Result>(
  run: Operation<T>,
  config: OpenAPIConfig = {}
): Promise<ResultData<T>> {
  return withClient(config, async (client) => unwrap(await run(client)));
}

export function openapiConditional<T extends Result>(
  run: Operation<T>,
  config: OpenAPIConfig
): Promise<ConditionalGetResult<ResultData<T>>> {
  return withClient(config, async (client) => {
    const result = await run(client);
    const etag = strongEntityTag(result.response.headers.get('etag'));
    if (result.response.status === 304) return { notModified: true, etag };
    return { notModified: false, data: unwrap(result), etag };
  });
}
