import type { EventOccurrence } from '@/lib/validation/series.schema';
import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';

type Schemas = components['schemas'];
export type ReferenceComparison = Schemas['ReferenceComparison'];
export type ReferenceBand = Schemas['ReferenceBand'];

export const referenceSetsAPI = {
  list: (signal: AbortSignal) =>
    openapiRequest('get', '/api/reference-sets', { cache: 'no-store' }, { signal }),
  create: (body: Schemas['ReferenceCreate'], key: string) =>
    openapiRequest(
      'post',
      '/api/reference-sets',
      { body, params: { header: { 'Idempotency-Key': key } } },
      {}
    ),
  compare: (
    set_id: string,
    run_id: string,
    event_anchor_kind: string | undefined,
    occurrence: EventOccurrence,
    signal: AbortSignal
  ) =>
    openapiRequest(
      'get',
      '/api/reference-sets/{set_id}/runs/{run_id}',
      {
        cache: 'no-store',
        params: { path: { set_id, run_id }, query: { event_anchor_kind, occurrence } },
      },
      { signal }
    ),
};
