import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

type Schemas = components['schemas'];
export type CalibrationDeclaration = Schemas['RunCalibrationDeclare'];
export type DeclaredCalibration = Schemas['RunCalibrationRead'];

export const runCalibrationsAPI = {
  list: (runId: string, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/runs/{run_id}/calibrations',
      { params: { path: { run_id: runId } } },
      config
    ),

  declare: (runId: string, metricId: string, body: CalibrationDeclaration, key: string) =>
    openapiRequest('put', '/api/runs/{run_id}/calibrations/{metric_id}', {
      params: {
        path: { run_id: runId, metric_id: metricId },
        header: { 'Idempotency-Key': key },
      },
      body,
    }),

  remove: (runId: string, metricId: string, key: string) =>
    openapiRequest('delete', '/api/runs/{run_id}/calibrations/{metric_id}', {
      params: {
        path: { run_id: runId, metric_id: metricId },
        header: { 'Idempotency-Key': key },
      },
    }),
};
