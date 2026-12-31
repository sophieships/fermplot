import { z } from 'zod';
import { DataRevisionSchema } from '@/lib/validation/common.schema';
import {
  type DeviationNoteRequest,
  DeviationNoteRequestSchema,
  type EditValueRequest,
  EditValueRequestSchema,
  type MeasurementSelectionRequest,
  MeasurementSelectionRequestSchema,
  type PointAddress,
  type ReverseActionRequest,
  ReverseActionRequestSchema,
} from '@/lib/validation/curation.schema';
import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import { parseRequest } from '../parse-request';

type Schemas = components['schemas'];
export type CurationAction = Schemas['CurationActionResponse'];
export type CurationMutationResponse = Schemas['CurationMutationResponse'];
export type CurationJobReceipt = Schemas['CurationJobReceiptRead'];
export type CurationMetric = Schemas['CurationMetric'];

const MutationRevisionsSchema = z.looseObject({
  run_data_revisions: z.array(z.looseObject({ data_revision: DataRevisionSchema })),
});
const ReversalRevisionsSchema = MutationRevisionsSchema.partial();

export const curationAPI = {
  listFlaggedPoints: (
    runId: string,
    query: { limit: number; offset: number } & Partial<PointAddress>,
    signal: AbortSignal
  ) =>
    openapiRequest(
      'get',
      '/api/runs/{run_id}/flagged-points',
      { params: { path: { run_id: runId }, query } },
      { signal }
    ),

  listRunActions: (runId: string, page: { limit: number; offset: number }) =>
    openapiRequest('get', '/api/runs/{run_id}/curation-actions', {
      params: { path: { run_id: runId }, query: page },
    }),

  listRunCurationMetrics: (runId: string) =>
    openapiRequest('get', '/api/runs/{run_id}/curation-metrics', {
      params: { path: { run_id: runId } },
    }),

  listMetricMeasurements: async (
    runId: string,
    window: { measurementTypeId?: string; startHours: number | null; endHours: number | null }
  ) => {
    const { measurements } = await openapiRequest('get', '/api/data/normalized', {
      params: {
        query: {
          run_id: runId,
          measurement_type_id: window.measurementTypeId,
          start_hours: window.startHours ?? undefined,
          end_hours: window.endHours ?? undefined,
        },
      },
    });

    return {
      measurements: measurements.map((point) => ({
        data_source_id: point.data_source_id,
        column_name: point.column_name,
        row_index: point.row_index,
        measurement_type_id: point.measurement_type_id,
        unit: point.unit,
        time_hours: point.time_hours,
        value_numeric: point.value_numeric,
        curated_value_numeric: point.curated_value_numeric,
        curated_quality: point.curated_quality,
      })),
    };
  },

  markInvalid: (data: MeasurementSelectionRequest, key: string) =>
    openapiRequest(
      'post',
      '/api/curation/measurements/mark-invalid',
      {
        body: parseRequest(MeasurementSelectionRequestSchema, data),
        params: { header: { 'Idempotency-Key': key } },
      },
      { schema: MutationRevisionsSchema }
    ),

  markSuspect: (data: MeasurementSelectionRequest, key: string) =>
    openapiRequest(
      'post',
      '/api/curation/measurements/mark-suspect',
      {
        body: parseRequest(MeasurementSelectionRequestSchema, data),
        params: { header: { 'Idempotency-Key': key } },
      },
      { schema: MutationRevisionsSchema }
    ),

  restoreQuality: (data: MeasurementSelectionRequest, key: string) =>
    openapiRequest(
      'post',
      '/api/curation/measurements/restore-quality',
      {
        body: parseRequest(MeasurementSelectionRequestSchema, data),
        params: { header: { 'Idempotency-Key': key } },
      },
      { schema: MutationRevisionsSchema }
    ),

  addDeviationNote: (data: DeviationNoteRequest, key: string) =>
    openapiRequest('post', '/api/curation/measurements/deviation-note', {
      body: parseRequest(DeviationNoteRequestSchema, data),
      params: { header: { 'Idempotency-Key': key } },
    }),

  editValue: (data: EditValueRequest, key: string) =>
    openapiRequest(
      'post',
      '/api/curation/measurements/edit-value',
      {
        body: parseRequest(EditValueRequestSchema, data),
        params: { header: { 'Idempotency-Key': key } },
      },
      { schema: MutationRevisionsSchema }
    ),

  reverseAction: (actionId: string, data: ReverseActionRequest, key: string) =>
    openapiRequest(
      'post',
      '/api/curation/actions/{action_id}/reverse',
      {
        body: parseRequest(ReverseActionRequestSchema, data),
        params: { path: { action_id: actionId }, header: { 'Idempotency-Key': key } },
      },
      { schema: ReversalRevisionsSchema }
    ),
};

export type StoredPoint = Awaited<
  ReturnType<typeof curationAPI.listMetricMeasurements>
>['measurements'][number];
