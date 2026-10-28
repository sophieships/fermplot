import {
  type CurationAction,
  type CurationActionListResponse,
  CurationActionListResponseSchema,
  CurationActionSchema,
  type CurationMetricListResponse,
  CurationMetricListResponseSchema,
  type CurationMutationResponse,
  CurationMutationResponseSchema,
  type DeviationNoteRequest,
  DeviationNoteRequestSchema,
  type EditValueRequest,
  EditValueRequestSchema,
  type MeasurementSelectionRequest,
  MeasurementSelectionRequestSchema,
  type NormalizedMeasurementsResponse,
  NormalizedMeasurementsResponseSchema,
  type CurationReverseResponse,
  CurationReverseResponseSchema,
  type ReverseActionRequest,
  ReverseActionRequestSchema,
} from '@/lib/validation/curation.schema';
import { apiClient } from '../client';
import { ValidationError } from '../errors';
import type { RequestConfig } from '../types';

function parseRequest<T>(schema: { parse: (value: unknown) => T }, data: unknown): T {
  try {
    return schema.parse(data);
  } catch (error) {
    throw new ValidationError('Request validation failed', error);
  }
}

function command(key: string, schema: RequestConfig['schema']): RequestConfig {
  return { headers: { 'Idempotency-Key': key }, schema };
}

export const curationAPI = {
  listRunActions: (runId: string, page: { limit: number; offset: number }) =>
    apiClient.get<CurationActionListResponse>(
      `/runs/${encodeURIComponent(runId)}/curation-actions`,
      {
        params: page,
        schema: CurationActionListResponseSchema,
      }
    ),

  listRunCurationMetrics: (runId: string) =>
    apiClient.get<CurationMetricListResponse>(
      `/runs/${encodeURIComponent(runId)}/curation-metrics`,
      { schema: CurationMetricListResponseSchema }
    ),

  listMetricMeasurements: (
    runId: string,
    window: { measurementTypeId: string; startHours: number | null; endHours: number | null }
  ) =>
    apiClient.get<NormalizedMeasurementsResponse>('/data/normalized', {
      params: {
        run_id: runId,
        measurement_type_id: window.measurementTypeId,
        start_hours: window.startHours ?? undefined,
        end_hours: window.endHours ?? undefined,
      },
      schema: NormalizedMeasurementsResponseSchema,
    }),

  markInvalid: (data: MeasurementSelectionRequest, key: string) =>
    apiClient.post<CurationMutationResponse>(
      '/curation/measurements/mark-invalid',
      parseRequest(MeasurementSelectionRequestSchema, data),
      command(key, CurationMutationResponseSchema)
    ),

  markSuspect: (data: MeasurementSelectionRequest, key: string) =>
    apiClient.post<CurationMutationResponse>(
      '/curation/measurements/mark-suspect',
      parseRequest(MeasurementSelectionRequestSchema, data),
      command(key, CurationMutationResponseSchema)
    ),

  restoreQuality: (data: MeasurementSelectionRequest, key: string) =>
    apiClient.post<CurationMutationResponse>(
      '/curation/measurements/restore-quality',
      parseRequest(MeasurementSelectionRequestSchema, data),
      command(key, CurationMutationResponseSchema)
    ),

  addDeviationNote: (data: DeviationNoteRequest, key: string) =>
    apiClient.post<CurationAction>(
      '/curation/measurements/deviation-note',
      parseRequest(DeviationNoteRequestSchema, data),
      command(key, CurationActionSchema)
    ),

  editValue: (measurementId: string, data: EditValueRequest, key: string) =>
    apiClient.post<CurationMutationResponse>(
      `/curation/measurements/${encodeURIComponent(measurementId)}/edit-value`,
      parseRequest(EditValueRequestSchema, data),
      command(key, CurationMutationResponseSchema)
    ),

  reverseAction: (actionId: string, data: ReverseActionRequest, key: string) =>
    apiClient.post<CurationReverseResponse>(
      `/curation/actions/${encodeURIComponent(actionId)}/reverse`,
      parseRequest(ReverseActionRequestSchema, data),
      command(key, CurationReverseResponseSchema)
    ),
};
