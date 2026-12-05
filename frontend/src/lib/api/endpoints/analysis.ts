import { z } from 'zod';
import type { components, paths } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import { type StoredWarnings, StoredWarningsSchema } from '../stored-warnings';
import type { RequestConfig } from '../types';

export type AnalysisRunsListParams = NonNullable<
  paths['/api/analysis-runs']['get']['parameters']['query']
>;

type WirePage = components['schemas']['AnalysisRunListResponse'];
export type AnalysisRunListItem = Omit<WirePage['analysis_runs'][number], 'warnings'> & {
  warnings: StoredWarnings | null;
};
type AnalysisRunList = Omit<WirePage, 'analysis_runs'> & {
  analysis_runs: AnalysisRunListItem[];
};

const AnalysisWarnings = z.looseObject({
  analysis_runs: z.array(
    z.looseObject({
      warnings: StoredWarningsSchema.nullish().transform((warnings) => warnings ?? null),
    })
  ),
});

export const analysisAPI = {
  list: (params?: AnalysisRunsListParams, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/analysis-runs',
      { params: { query: params } },
      { ...config, params: undefined, schema: AnalysisWarnings }
    ) as Promise<AnalysisRunList>,
};
