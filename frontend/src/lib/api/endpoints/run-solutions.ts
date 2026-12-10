import type { components, paths } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

type Schemas = components['schemas'];
export type SolutionDeclaration =
  paths['/api/runs/{run_id}/solutions']['post']['requestBody']['content']['application/json'];
export type DeclaredSolution = Schemas['RunSolutionRead'];
export type SolutionAddition = Schemas['AdditionDeclare'];

export const runSolutionsAPI = {
  list: (runId: string, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/runs/{run_id}/solutions',
      { params: { path: { run_id: runId } } },
      config
    ),

  declare: (runId: string, body: SolutionDeclaration, key: string) =>
    openapiRequest('post', '/api/runs/{run_id}/solutions', {
      params: { path: { run_id: runId }, header: { 'Idempotency-Key': key } },
      body,
    }),

  replace: (runId: string, solutionId: string, body: SolutionDeclaration, key: string) =>
    openapiRequest('put', '/api/runs/{run_id}/solutions/{solution_id}', {
      params: {
        path: { run_id: runId, solution_id: solutionId },
        header: { 'Idempotency-Key': key },
      },
      body,
    }),

  remove: (runId: string, solutionId: string, key: string) =>
    openapiRequest('delete', '/api/runs/{run_id}/solutions/{solution_id}', {
      params: {
        path: { run_id: runId, solution_id: solutionId },
        header: { 'Idempotency-Key': key },
      },
    }),

  addAddition: (runId: string, solutionId: string, body: SolutionAddition, key: string) =>
    openapiRequest('post', '/api/runs/{run_id}/solutions/{solution_id}/additions', {
      params: {
        path: { run_id: runId, solution_id: solutionId },
        header: { 'Idempotency-Key': key },
      },
      body,
    }),

  removeAddition: (runId: string, solutionId: string, additionId: string, key: string) =>
    openapiRequest('delete', '/api/runs/{run_id}/solutions/{solution_id}/additions/{addition_id}', {
      params: {
        path: { run_id: runId, solution_id: solutionId, addition_id: additionId },
        header: { 'Idempotency-Key': key },
      },
    }),
};
