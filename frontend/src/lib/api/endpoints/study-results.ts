import {
  type PreparedStudy,
  PreparedStudySchema,
  type SortDirection,
} from '@/lib/validation/prepared-study.schema';
import { type PreparedSummary, PreparedSummarySchema } from '@/lib/validation/study-summary.schema';
import {
  type StudyEffectsRead,
  StudyEffectsReadSchema,
} from '@/lib/validation/study-effects.schema';
import type { ConditionKind } from '@/lib/validation/experiment-design.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

export type MatrixParams = {
  run_ids?: readonly string[];
  reference_run_ids?: readonly string[];
  response_ids?: readonly string[];
  limit: number;
  offset: number;
  sort_response_id?: string;
  direction?: SortDirection;
  factor_version_ids?: string;
  condition_kind?: ConditionKind;
  sort?: string;
  group_by?: 'treatment';
  value_filter?: string;
};
export type SummaryParams = Pick<
  MatrixParams,
  'run_ids' | 'reference_run_ids' | 'response_ids' | 'limit' | 'offset'
> & {
  factor_id?: string;
  second_factor_id?: string;
  condition_kind?: ConditionKind;
};
/** A matrix export names either the live selection or one frozen completion milestone. */
type MatrixExportParams = { format: 'csv' | 'json' } & (
  | MatrixParams
  | { completion_snapshot_id: string }
);

function path(experimentId: string, resource: string) {
  return `/experiments/${encodeURIComponent(experimentId)}/${resource}`;
}

export const studyResultsAPI = {
  matrix: (experimentId: string, params: MatrixParams, config: RequestConfig = {}) =>
    apiClient.get<PreparedStudy>(path(experimentId, 'matrix'), {
      ...config,
      cache: 'no-store',
      params,
      schema: PreparedStudySchema,
    }),
  summary: (experimentId: string, params: SummaryParams, config: RequestConfig = {}) =>
    apiClient.get<PreparedSummary>(path(experimentId, 'summary'), {
      ...config,
      cache: 'no-store',
      params,
      schema: PreparedSummarySchema,
    }),
  effects: (experimentId: string, config: RequestConfig = {}) =>
    apiClient.get<StudyEffectsRead>(path(experimentId, 'effects'), {
      ...config,
      cache: 'no-store',
      schema: StudyEffectsReadSchema,
    }),
  exportMatrix: (experimentId: string, params: MatrixExportParams, config: RequestConfig = {}) =>
    apiClient.getBlob(path(experimentId, 'export'), {
      ...config,
      cache: 'no-store',
      params: { ...params, representation: 'matrix' },
    }),
};
