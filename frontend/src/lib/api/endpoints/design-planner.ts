import type { components } from '../generated/openapi';
import { openapiRequest, openapiVersionedPost } from '../openapi-client';
import { requireVersionedPage } from './experiment-design';

export type DesignProposalRequest = components['schemas']['PlannerRequest'];
export type DesignProposalPreview = components['schemas']['PlannerPreview'];
export type SizingRequest = components['schemas']['SizingRequest'];
export type SizingRead = components['schemas']['SizingRead'];

export async function sizeDesign(id: string, body: SizingRequest, signal: AbortSignal) {
  const response = await openapiVersionedPost(
    '/api/experiments/{experiment_id}/design-proposals/sizing',
    { params: { path: { experiment_id: id } }, body },
    { signal }
  );
  return requireVersionedPage(id, response);
}

export async function previewDesign(id: string, body: DesignProposalRequest, signal: AbortSignal) {
  const response = await openapiVersionedPost(
    '/api/experiments/{experiment_id}/design-proposals/preview',
    { params: { path: { experiment_id: id } }, body },
    { signal }
  );
  return requireVersionedPage(id, response);
}

export type DesignAdoption =
  | components['schemas']['PlannerApply']
  | components['schemas']['SizingApply'];
export type AdoptedDesign = components['schemas']['PlannerHistory']['designs'][number];
export type SizingRecord = components['schemas']['SizingRecord'];

export function adoptDesign(id: string, body: DesignAdoption, key: string, etag: string) {
  return openapiRequest('post', '/api/experiments/{experiment_id}/design-proposals/apply', {
    body,
    params: {
      path: { experiment_id: id },
      header: { 'Idempotency-Key': key, 'If-Match': etag },
    },
  });
}

export function designHistory(id: string, offset: number, signal: AbortSignal) {
  return openapiRequest(
    'get',
    '/api/experiments/{experiment_id}/design-proposals/history',
    { params: { path: { experiment_id: id }, query: { limit: 5, offset } } },
    { signal }
  );
}
