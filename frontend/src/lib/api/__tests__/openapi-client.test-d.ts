import { expectTypeOf } from 'vitest';
import type { RunListResponse } from '../endpoints/runs';
import { openapiRequest } from '../openapi-client';

const runs = openapiRequest('get', '/api/runs', {});
expectTypeOf(runs).toEqualTypeOf<Promise<RunListResponse>>();

// @ts-expect-error Response parsing belongs to the transport.
void openapiRequest('get', '/api/runs', { parseAs: 'text' });

// @ts-expect-error The runs list is the generated response object.
export const text: Promise<string> = runs;

// @ts-expect-error The comparison route has no GET operation.
void openapiRequest('get', '/api/runs/compare', {});

// @ts-expect-error The detail route needs a run_id.
void openapiRequest('get', '/api/runs/{run_id}', { params: { path: {} } });

const fetchOverride = {
  params: { query: { limit: 5 } },
  fetch: async () => new Response(),
};
// @ts-expect-error An operation must use the shared transport.
void openapiRequest('get', '/api/runs', fetchOverride);
