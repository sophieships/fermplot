// ⚠️ PLACEHOLDER — NOT BACKED BY PRODUCTION API. Do not extend without implementing the backend first.
// Intentionally excluded from frontend/src/lib/api/index.ts.
import { z } from 'zod';
import {
  type BioprocessBatch,
  BioprocessBatchSchema,
  type BioprocessRow,
  BioprocessRowSchema,
} from '@/lib/validation/bioprocess.schema';
import { PaginationSchema } from '@/lib/validation/common.schema';
import { apiClient } from '../client';
import type { PaginatedResponse } from '../types';

const BioprocessListResponseSchema = z.object({
  data: z.array(BioprocessRowSchema),
  pagination: PaginationSchema,
});

const BioprocessBatchListSchema = z.array(BioprocessBatchSchema);

export interface CreateBioprocessDTO {
  name: string;
  description?: string;
  bioreactorType: BioprocessBatch['bioreactorType'];
  metadata: BioprocessBatch['metadata'];
}

export interface UpdateBioprocessDTO {
  name?: string;
  description?: string;
  phase?: BioprocessBatch['phase'];
  endDate?: string;
  metadata?: Partial<BioprocessBatch['metadata']>;
}

export interface BioprocessFilters {
  status?: 'active' | 'complete' | 'failed';
  phase?: BioprocessBatch['phase'];
  bioreactorType?: BioprocessBatch['bioreactorType'];
  startDate?: string;
  endDate?: string;
}

export const bioprocessAPI = {
  list: (params?: { page?: number; pageSize?: number; filters?: BioprocessFilters }) =>
    apiClient.get<PaginatedResponse<BioprocessRow>>('/bioprocess/batches', {
      params: {
        ...(params?.page !== undefined && { page: params.page }),
        ...(params?.pageSize !== undefined && { pageSize: params.pageSize }),
        ...params?.filters,
      },
      schema: BioprocessListResponseSchema,
    }),

  get: (id: string) =>
    apiClient.get<BioprocessBatch>(`/bioprocess/batches/${id}`, {
      schema: BioprocessBatchSchema,
    }),

  create: (data: CreateBioprocessDTO) =>
    apiClient.post<BioprocessBatch>('/bioprocess/batches', data, {
      schema: BioprocessBatchSchema,
    }),

  update: (id: string, data: UpdateBioprocessDTO) =>
    apiClient.patch<BioprocessBatch>(`/bioprocess/batches/${id}`, data, {
      schema: BioprocessBatchSchema,
    }),

  delete: (id: string) =>
    apiClient.delete<{ success: boolean; id: string }>(`/bioprocess/batches/${id}`),

  summary: (id: string) =>
    apiClient.get<{
      totalMeasurements: number;
      averageYield: number;
      peakCellDensity: number;
      duration: string;
      status: string;
    }>(`/bioprocess/batches/${id}/summary`),

  export: (id: string, format: 'csv' | 'json' | 'pdf' = 'csv') =>
    apiClient.get<Blob>(`/bioprocess/batches/${id}/export`, {
      params: { format },
      headers: {
        Accept:
          format === 'pdf' ? 'application/pdf' : format === 'csv' ? 'text/csv' : 'application/json',
      },
    }),

  listAll: () =>
    apiClient.get<BioprocessBatch[]>('/bioprocess/batches/all', {
      schema: BioprocessBatchListSchema,
    }),

  startMeasurement: (batchId: string, sensorIds: string[]) =>
    apiClient.post<{ sessionId: string; status: string }>(
      `/bioprocess/batches/${batchId}/measurements/start`,
      { sensorIds }
    ),

  stopMeasurement: (batchId: string, sessionId: string) =>
    apiClient.post<{ status: string; measurementCount: number }>(
      `/bioprocess/batches/${batchId}/measurements/stop`,
      { sessionId }
    ),
};
