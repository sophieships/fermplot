import { apiClient } from '../client';
import { 
  BioprocessBatchSchema, 
  BioprocessRowSchema,
  type BioprocessBatch,
  type BioprocessRow
} from '@/lib/validation/bioprocess.schema';
import { PaginationSchema } from '@/lib/validation/common.schema';
import { z } from 'zod';
import type { PaginatedResponse } from '../types';

// Response schemas
const BioprocessListResponseSchema = z.object({
  data: z.array(BioprocessRowSchema),
  pagination: PaginationSchema,
});

const BioprocessBatchListSchema = z.array(BioprocessBatchSchema);

// Request DTOs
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

// API endpoints
export const bioprocessAPI = {
  // List all batches with pagination
  list: (params?: {
    page?: number;
    pageSize?: number;
    filters?: BioprocessFilters;
  }) => apiClient.get<PaginatedResponse<BioprocessRow>>('/bioprocess/batches', {
    params: {
      ...(params?.page !== undefined && { page: params.page }),
      ...(params?.pageSize !== undefined && { pageSize: params.pageSize }),
      ...params?.filters,
    },
    schema: BioprocessListResponseSchema,
  }),

  // Get single batch with full details
  get: (id: string) =>
    apiClient.get<BioprocessBatch>(`/bioprocess/batches/${id}`, {
      schema: BioprocessBatchSchema,
    }),

  // Create new batch
  create: (data: CreateBioprocessDTO) =>
    apiClient.post<BioprocessBatch>('/bioprocess/batches', data, {
      schema: BioprocessBatchSchema,
    }),

  // Update batch
  update: (id: string, data: UpdateBioprocessDTO) =>
    apiClient.patch<BioprocessBatch>(`/bioprocess/batches/${id}`, data, {
      schema: BioprocessBatchSchema,
    }),

  // Delete batch
  delete: (id: string) =>
    apiClient.delete<{ success: boolean; id: string }>(`/bioprocess/batches/${id}`),

  // Get batch summary statistics
  summary: (id: string) =>
    apiClient.get<{
      totalMeasurements: number;
      averageYield: number;
      peakCellDensity: number;
      duration: string;
      status: string;
    }>(`/bioprocess/batches/${id}/summary`),

  // Export batch data
  export: (id: string, format: 'csv' | 'json' | 'pdf' = 'csv') =>
    apiClient.get<Blob>(`/bioprocess/batches/${id}/export`, {
      params: { format },
      headers: {
        Accept: format === 'pdf' ? 'application/pdf' : 
                format === 'csv' ? 'text/csv' : 'application/json',
      },
    }),

  // Get all batches (no pagination, for dropdowns/selects)
  listAll: () =>
    apiClient.get<BioprocessBatch[]>('/bioprocess/batches/all', {
      schema: BioprocessBatchListSchema,
    }),

  // Start a new measurement session
  startMeasurement: (batchId: string, sensorIds: string[]) =>
    apiClient.post<{ sessionId: string; status: string }>(
      `/bioprocess/batches/${batchId}/measurements/start`,
      { sensorIds }
    ),

  // Stop measurement session
  stopMeasurement: (batchId: string, sessionId: string) =>
    apiClient.post<{ status: string; measurementCount: number }>(
      `/bioprocess/batches/${batchId}/measurements/stop`,
      { sessionId }
    ),
};