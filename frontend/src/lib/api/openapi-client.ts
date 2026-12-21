import createClient, {
  type Client,
  type ClientPathsWithMethod,
  defaultBodySerializer,
  type FetchOptions,
  type MaybeOptionalInit,
} from 'openapi-fetch';
import type { SuccessResponse } from 'openapi-typescript-helpers';
import { apiClient, appendQueryParams, type ConditionalGetResult, combineSignals } from './client';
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

type Api = Client<paths>;
type Method = Parameters<Api['request']>[0];
type Route<M extends Method> = ClientPathsWithMethod<Api, M>;
type EmptyResponseAsNull<T> = T extends undefined ? null : T;
// The fetch library's response transform widens tuples and drops null-only fields.
type Data<M extends Method, P extends Route<M>> = paths[P][M] extends {
  responses: infer Responses extends Record<string | number, unknown>;
}
  ? EmptyResponseAsNull<SuccessResponse<Responses>>
  : never;
const controls = ['Request', 'baseUrl', 'fetch', 'middleware', 'requestInitExt'] as const;
const codecs = ['bodySerializer', 'pathSerializer', 'querySerializer', 'parseAs'] as const;
const ownedOptions = [...controls, ...codecs] as const;
type OwnedOption = (typeof ownedOptions)[number] | 'method';
type OperationOptions<T> = T extends {
  requestBody?: { content: { 'multipart/form-data': unknown } };
}
  ? { [K in keyof FetchOptions<T>]: K extends 'body' ? FormData : FetchOptions<T>[K] }
  : FetchOptions<T>;
type Init<M extends Method, P extends Route<M>> = Omit<OperationOptions<paths[P][M]>, OwnedOption> &
  Partial<Record<OwnedOption, never>>;

async function withClient<M extends Method, P extends Route<M>, T>(
  method: M,
  path: P,
  options: object,
  config: RequestConfig,
  send: (endpoint: string, config: RequestConfig) => Promise<T>
): Promise<T> {
  const override = ownedOptions.find((key) => key in options || key in config);
  if (override) throw new TypeError(`OpenAPI transport owns ${override}`);
  const { retry, timeout, workspaceId, params, schema, signal, headers, body, ...init } = config;
  const transport = { retry, timeout, workspaceId, params, schema };
  let result: Promise<T> | undefined;
  const client = createClient<paths>({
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
      if (typeof request.init.body === 'string')
        requestHeaders.set('Content-Type', 'application/json');
      // The deployment base replaces the /api prefix in the snapshot.
      result = send(pathname.slice('/api'.length) + search, {
        ...request.init,
        ...transport,
        headers: requestHeaders,
        body: request.init.body ?? body,
        signal: combineSignals(signal, request.init.signal),
      });
      await result;
      // The transport reads the body inside its retry loop. A 204 keeps the library from reading it again.
      return new Response(null, { status: 204 });
    },
  });
  const request = client.request<M, P, MaybeOptionalInit<paths[P], M>>;
  // The library's conditional tuple defers whether init is optional until the route is concrete.
  // eslint-disable-next-line no-restricted-syntax
  await request(...([method, path, options] as unknown as Parameters<typeof request>));
  if (!result) throw new Error('OpenAPI operation did not use the transport');
  return result;
}

export function openapiRequest<M extends Method, P extends Route<M>>(
  method: M,
  path: P,
  init: Init<NoInfer<M>, NoInfer<P>>,
  config: RequestConfig = {}
): Promise<Data<M, P>> {
  return withClient(method, path, init, config, (endpoint, init) =>
    apiClient.request<Data<M, P>>(endpoint, init)
  );
}

export function openapiConditional<P extends Route<'get'>>(
  path: P,
  init: Init<'get', NoInfer<P>>,
  config: RequestConfig
): Promise<ConditionalGetResult<Data<'get', P>>> {
  return withClient('get', path, init, config, (endpoint, init) =>
    apiClient.getConditional<Data<'get', P>>(endpoint, init)
  );
}

export function openapiVersionedPost<P extends Route<'post'>>(
  path: P,
  init: Init<'post', NoInfer<P>>,
  config: RequestConfig
) {
  return withClient('post', path, init, config, (endpoint, init) =>
    apiClient.requestWithEtag<Data<'post', P>>(endpoint, init)
  );
}
