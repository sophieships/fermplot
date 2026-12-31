import { queryOptions } from '@tanstack/react-query';
import { runKeys } from '@/lib/run-query-keys';
import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';

type Schemas = components['schemas'];
export type RunScale = Schemas['RunScaleRead'];
export type Vessel = Schemas['VesselRead'];
export type VesselFields = Schemas['VesselFields'];
export type VesselReceipt = Schemas['VesselReceipt'];
export type Assignment = Schemas['RunVesselSet'];

export function matchesScaleSnapshot(scale: RunScale, revision: string, catalog: string) {
  return scale.data_revision === revision && scale.catalog_fingerprint === catalog;
}

export function scaleQuery(scope: string, id: string, revision: string, catalog: string) {
  return queryOptions({
    queryKey: [...runKeys.scale(scope, id), revision, catalog],
    queryFn: ({ signal }) =>
      openapiRequest(
        'get',
        '/api/runs/{run_id}/scale',
        {
          params: { path: { run_id: id } },
        },
        { signal }
      ),
    refetchOnMount: 'always',
  });
}

export const scaleAPI = {
  async vessels(signal: AbortSignal) {
    const vessels: Schemas['VesselRead'][] = [];
    let cursor: string | undefined;
    do {
      const page = await openapiRequest(
        'get',
        '/api/vessels',
        {
          params: { query: { limit: 100, cursor } },
        },
        { signal }
      );
      vessels.push(...page.items);
      cursor = page.next_cursor ?? undefined;
    } while (cursor);
    return vessels;
  },
  saveVessel: (vessel: Vessel | null, body: VesselFields, key: string) => {
    const header = { 'Idempotency-Key': key };
    if (!vessel) return openapiRequest('post', '/api/vessels', { params: { header }, body });
    return openapiRequest('put', '/api/vessels/{vessel_id}', {
      params: {
        path: { vessel_id: vessel.id },
        header: { ...header, 'if-match': `"vessel:${vessel.id}:${vessel.record_revision}"` },
      },
      body,
    });
  },
  assign: (runId: string, body: Assignment, key: string) =>
    openapiRequest('put', '/api/runs/{run_id}/vessel', {
      params: { path: { run_id: runId }, header: { 'Idempotency-Key': key } },
      body,
    }),
};
