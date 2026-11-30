import { openapiRequest } from '../openapi-client';
import { readStoredWarnings } from '../stored-warnings';
import type { RequestConfig } from '../types';

interface AnalysisRunsListParams {
  run_id?: string;
  limit?: number;
  offset?: number;
}

export const analysisAPI = {
  list: async (params?: AnalysisRunsListParams, config: RequestConfig = {}) => {
    const page = await openapiRequest(
      'get',
      '/api/analysis-runs',
      { params: { query: params } },
      { ...config, params: undefined, schema: undefined }
    );
    return {
      ...page,
      analysis_runs: page.analysis_runs.map((run) => ({
        ...run,
        warnings: run.warnings ? readStoredWarnings(run.warnings) : null,
      })),
    };
  },
};

export type AnalysisRunListItem = Awaited<
  ReturnType<typeof analysisAPI.list>
>['analysis_runs'][number];
