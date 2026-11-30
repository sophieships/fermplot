import { z } from 'zod';
import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import { type StoredWarnings, StoredWarningsSchema } from '../stored-warnings';
import type { RequestConfig } from '../types';

interface AnalysisRunsListParams {
  run_id?: string;
  limit?: number;
  offset?: number;
}

type WirePage = components['schemas']['AnalysisRunListResponse'];
export type AnalysisRunListItem = Omit<WirePage['analysis_runs'][number], 'warnings'> & {
  warnings: StoredWarnings | null;
};
type AnalysisRunList = Omit<WirePage, 'analysis_runs'> & {
  analysis_runs: AnalysisRunListItem[];
};

const AnalysisWarnings = z.transform(
  (page: WirePage): AnalysisRunList => ({
    ...page,
    analysis_runs: page.analysis_runs.map((run) => ({
      ...run,
      warnings: run.warnings ? StoredWarningsSchema.parse(run.warnings) : null,
    })),
  })
);

export const analysisAPI = {
  list: (params?: AnalysisRunsListParams, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/analysis-runs',
      { params: { query: params } },
      { ...config, params: undefined, schema: AnalysisWarnings }
    ) as Promise<AnalysisRunList>,
};
