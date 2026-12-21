import type { ConditionKind } from '@/lib/validation/experiment-design.schema';
import {
  PreparedReplicateKindSchema,
  type SortDirection,
} from '@/lib/validation/prepared-study.schema';
import { apiClient } from '../client';
import type { components, operations } from '../generated/openapi';
import { openapiConditional, openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

const EFFECTS_READ_TIMEOUT_MS = 90_000;

type Schemas = components['schemas'];
export type PreparedStudy = Schemas['PreparedStudy'];
export type PreparedCell = Schemas['PreparedCell'];
export type PreparedRun = Schemas['PreparedRun'];
export type PreparedResponse = Schemas['PreparedResponse'];
export type PreparedFactorColumn = Schemas['PreparedFactorColumn'];
export type PreparedSummary = Schemas['PreparedSummary'];
export type SummaryOptions = Schemas['SummaryOptions'];
export type SummaryRunContext = Schemas['SummaryRunContext'];
export type CohortSummary = Schemas['CohortSummary'];
export type ResponseSummary = Schemas['ResponseSummary'];
export type SummaryPlotPoint = Schemas['SummaryPlotPoint'];
export type SummaryPlotCondition = Schemas['SummaryPlotCondition'];
export type FactorValueSummary = Schemas['FactorValueSummary'];
export type RunStatistics = Schemas['RunStatistics'];
export type StudyEffectsRead = Schemas['StudyEffectsRead'];
export type EffectsPrediction = Schemas['EffectsPredictionRead'];
export type EffectsPredictionQuery =
  operations['get_experiment_effects_prediction']['parameters']['query'];
export type EffectsEquipmentRequest =
  operations['check_experiment_effects_equipment']['requestBody']['content']['application/json'];
export type EffectsEquipmentRead = Schemas['EffectsEquipmentRead'];
export type EquipmentPoint = Schemas['EquipmentPoint'];
export type EffectsFit = Schemas['EffectsFit'];
export type EffectsScreeningFit = Schemas['EffectsScreeningFit'];
export type EffectsRefusal = Schemas['EffectsRefusal'];
export type ResponseEffects = Schemas['ResponseEffects'];
export type EffectsRefusalReason = EffectsRefusal['reason'];
export type WithheldReason = NonNullable<ResponseEffects['withheld']>;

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

function selectionQuery<T extends SummaryParams | MatrixParams>(params: T) {
  return {
    ...params,
    run_ids: params.run_ids?.slice(),
    reference_run_ids: params.reference_run_ids?.slice(),
    response_ids: params.response_ids?.slice(),
  };
}

export const studyResultsAPI = {
  matrix: async (experimentId: string, params: MatrixParams, config: RequestConfig = {}) => {
    const matrix = await openapiRequest(
      'get',
      '/api/experiments/{experiment_id}/matrix',
      {
        cache: 'no-store',
        params: { path: { experiment_id: experimentId }, query: selectionQuery(params) },
      },
      { ...config, params: undefined, schema: undefined }
    );
    return {
      ...matrix,
      rows: matrix.rows.map((row) => {
        const unit = row.unit;
        if (!unit) return row;
        const kind = PreparedReplicateKindSchema.safeParse(unit.replicate_kind);
        if (kind.success && kind.data !== unit.replicate_kind) {
          return { ...row, unit: { ...unit, replicate_kind: kind.data } };
        }
        return row;
      }),
    };
  },
  summary: (experimentId: string, params: SummaryParams, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/experiments/{experiment_id}/summary',
      {
        cache: 'no-store',
        params: { path: { experiment_id: experimentId }, query: selectionQuery(params) },
      },
      { ...config, params: undefined, schema: undefined }
    ),
  effects: (experimentId: string, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/experiments/{experiment_id}/effects',
      { cache: 'no-store', params: { path: { experiment_id: experimentId } } },
      { ...config, schema: undefined, timeout: config.timeout ?? EFFECTS_READ_TIMEOUT_MS }
    ),
  effectsPrediction: (
    experimentId: string,
    query: EffectsPredictionQuery,
    config: RequestConfig = {}
  ) =>
    openapiConditional(
      '/api/experiments/{experiment_id}/effects/prediction',
      { cache: 'no-store', params: { path: { experiment_id: experimentId }, query } },
      {
        ...config,
        params: undefined,
        schema: undefined,
        timeout: config.timeout ?? EFFECTS_READ_TIMEOUT_MS,
      }
    ),
  effectsEquipment: (
    experimentId: string,
    body: EffectsEquipmentRequest,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'post',
      '/api/experiments/{experiment_id}/effects/equipment',
      { cache: 'no-store', params: { path: { experiment_id: experimentId } }, body },
      { ...config, schema: undefined, timeout: config.timeout ?? EFFECTS_READ_TIMEOUT_MS }
    ),
  effectsCapture: (experimentId: string, captureId: string, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/experiments/{experiment_id}/effects/captures/{capture_id}',
      {
        cache: 'no-store',
        params: { path: { experiment_id: experimentId, capture_id: captureId } },
      },
      { ...config, schema: undefined }
    ),
  exportMatrix: (experimentId: string, params: MatrixExportParams, config: RequestConfig = {}) =>
    apiClient.getBlob(`/experiments/${encodeURIComponent(experimentId)}/export`, {
      ...config,
      cache: 'no-store',
      params: { ...params, representation: 'matrix' },
    }),
};
