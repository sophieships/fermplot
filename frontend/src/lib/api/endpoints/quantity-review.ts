import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';
import type { QuantitySpec } from './runs';

export const quantityReviewAPI = {
  quantityReadings: (
    runId: string,
    analysisId: string,
    offset: number,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'get',
      '/api/runs/{run_id}/quantities/readings',
      {
        cache: 'no-store',
        params: { path: { run_id: runId }, query: { analysis_id: analysisId, offset } },
      },
      config
    ),
  quantityPhases: (runId: string, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/runs/{run_id}/phases',
      { cache: 'no-store', params: { path: { run_id: runId } } },
      config
    ),
  quantityInputs: (runId: string, suspect: boolean, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/runs/{run_id}/quantities/inputs',
      {
        cache: 'no-store',
        params: { path: { run_id: runId }, query: { include_suspect: suspect } },
      },
      config
    ),
  previewQuantity: (runId: string, spec: QuantitySpec) =>
    openapiRequest('post', '/api/runs/{run_id}/quantities/preview', {
      body: spec,
      params: { path: { run_id: runId } },
    }),
};
