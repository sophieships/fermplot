import {
  type CurationAction,
  type CurationActionListResponse,
  CurationActionListResponseSchema,
  CurationActionSchema,
  type DeviationNoteRequest,
  DeviationNoteRequestSchema,
  type EditValueRequest,
  EditValueRequestSchema,
  type MeasurementSelectionRequest,
  MeasurementSelectionRequestSchema,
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

  markInvalid: (data: MeasurementSelectionRequest) =>
    apiClient.post<CurationAction>(
      '/curation/measurements/mark-invalid',
      parseRequest(MeasurementSelectionRequestSchema, data),
      { schema: CurationActionSchema }
    ),

  markSuspect: (data: MeasurementSelectionRequest) =>
    apiClient.post<CurationAction>(
      '/curation/measurements/mark-suspect',
      parseRequest(MeasurementSelectionRequestSchema, data),
      { schema: CurationActionSchema }
    ),

  restoreQuality: (data: MeasurementSelectionRequest) =>
    apiClient.post<CurationAction>(
      '/curation/measurements/restore-quality',
      parseRequest(MeasurementSelectionRequestSchema, data),
      { schema: CurationActionSchema }
    ),

  addDeviationNote: (data: DeviationNoteRequest) =>
    apiClient.post<CurationAction>(
      '/curation/measurements/deviation-note',
      parseRequest(DeviationNoteRequestSchema, data),
      { schema: CurationActionSchema }
    ),

  editValue: (measurementId: string, data: EditValueRequest) =>
    apiClient.post<CurationAction>(
      `/curation/measurements/${encodeURIComponent(measurementId)}/edit-value`,
      parseRequest(EditValueRequestSchema, data),
      { schema: CurationActionSchema }
    ),

  reverseAction: (actionId: string, data: ReverseActionRequest) =>
    apiClient.post<CurationAction>(
      `/curation/actions/${encodeURIComponent(actionId)}/reverse`,
      parseRequest(ReverseActionRequestSchema, data),
      { schema: CurationActionSchema }
    ),
};
