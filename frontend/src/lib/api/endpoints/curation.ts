import {
  type CurationAction,
  type CurationActionListResponse,
  CurationActionListResponseSchema,
  CurationActionSchema,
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
  type ReverseActionRequest,
  ReverseActionRequestSchema,
} from '@/lib/validation/curation.schema';
import { apiClient } from '../client';
import { ValidationError } from '../errors';

function parseRequest<T>(schema: { parse: (value: unknown) => T }, data: unknown): T {
  try {
    return schema.parse(data);
  } catch (error) {
    throw new ValidationError('Request validation failed', error);
  }
}

export const curationAPI = {
  listRunActions: (runId: string) =>
    apiClient.get<CurationActionListResponse>(
      `/runs/${encodeURIComponent(runId)}/curation-actions`,
      {
        schema: CurationActionListResponseSchema,
      }
    ),

  listRunMeasurements: (runId: string) =>
    apiClient.get<NormalizedMeasurementsResponse>('/data/normalized', {
      params: { run_id: runId },
      schema: NormalizedMeasurementsResponseSchema,
    }),

  markInvalid: (data: MeasurementSelectionRequest) =>
    apiClient.post<CurationMutationResponse>(
      '/curation/measurements/mark-invalid',
      parseRequest(MeasurementSelectionRequestSchema, data),
      { schema: CurationMutationResponseSchema }
    ),

  markSuspect: (data: MeasurementSelectionRequest) =>
    apiClient.post<CurationMutationResponse>(
      '/curation/measurements/mark-suspect',
      parseRequest(MeasurementSelectionRequestSchema, data),
      { schema: CurationMutationResponseSchema }
    ),

  restoreQuality: (data: MeasurementSelectionRequest) =>
    apiClient.post<CurationMutationResponse>(
      '/curation/measurements/restore-quality',
      parseRequest(MeasurementSelectionRequestSchema, data),
      { schema: CurationMutationResponseSchema }
    ),

  addDeviationNote: (data: DeviationNoteRequest) =>
    apiClient.post<CurationAction>(
      '/curation/measurements/deviation-note',
      parseRequest(DeviationNoteRequestSchema, data),
      { schema: CurationActionSchema }
    ),

  editValue: (measurementId: string, data: EditValueRequest) =>
    apiClient.post<CurationMutationResponse>(
      `/curation/measurements/${encodeURIComponent(measurementId)}/edit-value`,
      parseRequest(EditValueRequestSchema, data),
      { schema: CurationMutationResponseSchema }
    ),

  reverseAction: (actionId: string, data: ReverseActionRequest) =>
    apiClient.post<CurationMutationResponse>(
      `/curation/actions/${encodeURIComponent(actionId)}/reverse`,
      parseRequest(ReverseActionRequestSchema, data),
      { schema: CurationMutationResponseSchema }
    ),
};
