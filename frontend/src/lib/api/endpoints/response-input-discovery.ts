import { apiClient } from '../client';
import type { RequestConfig } from '../types';
import {
  ResponseInputRunPageSchema,
  ResponseAcquisitionPageSchema,
  ResponseEventPageSchema,
  ResponsePhasePageSchema,
  SelectedMetricsReadSchema,
  type ResponseInputRunPage,
  type ResponseAcquisitionPage,
  type ResponseEventPage,
  type ResponsePhasePage,
  type SelectedMetricsRead,
} from '@/lib/validation/response-input-discovery.schema';

export type DiscoverySelection = { ids?: readonly string[]; limit?: number; offset?: number };
export type InputRunParams = DiscoverySelection & {
  include_references?: boolean;
  include_archived?: boolean;
  search?: string;
};
export type InputInstanceParams = DiscoverySelection & {
  as_reference?: boolean;
  source_kind?: 'timeseries' | 'assay';
  search?: string;
  event_type?: string;
  phase_type?: string;
};
const path = (studyId: string, runId?: string) =>
  `/experiments/${encodeURIComponent(studyId)}/response-input-runs${runId ? `/${encodeURIComponent(runId)}` : ''}`;
export const responseInputAPI = {
  runs: (studyId: string, params: InputRunParams, config: RequestConfig = {}) =>
    apiClient.get<ResponseInputRunPage>(path(studyId), {
      ...config,
      cache: 'no-store',
      params,
      schema: ResponseInputRunPageSchema,
    }),
  acquisitions: (
    studyId: string,
    runId: string,
    params: InputInstanceParams,
    config: RequestConfig = {}
  ) =>
    apiClient.get<ResponseAcquisitionPage>(`${path(studyId, runId)}/acquisitions`, {
      ...config,
      cache: 'no-store',
      params,
      schema: ResponseAcquisitionPageSchema,
    }),
  events: (
    studyId: string,
    runId: string,
    params: InputInstanceParams,
    config: RequestConfig = {}
  ) =>
    apiClient.get<ResponseEventPage>(`${path(studyId, runId)}/events`, {
      ...config,
      cache: 'no-store',
      params,
      schema: ResponseEventPageSchema,
    }),
  phases: (
    studyId: string,
    runId: string,
    params: InputInstanceParams,
    config: RequestConfig = {}
  ) =>
    apiClient.get<ResponsePhasePage>(`${path(studyId, runId)}/phases`, {
      ...config,
      cache: 'no-store',
      params,
      schema: ResponsePhasePageSchema,
    }),
  metrics: (ids: readonly string[], config: RequestConfig = {}) =>
    apiClient.get<SelectedMetricsRead>('/metric-types/selected', {
      ...config,
      cache: 'no-store',
      params: { ids },
      schema: SelectedMetricsReadSchema,
    }),
};
