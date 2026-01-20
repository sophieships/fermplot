// NOTE: Placeholder endpoints. Backend exposes `/upload` rather than `/files/*`.
import { z } from 'zod';
import {
  type FileProcessingStatus,
  FileUploadSchema,
  type ProcessedFile,
  ProcessedFileSchema,
  type UploadResponse,
  UploadResponseSchema,
} from '@/lib/validation/file-upload.schema';
import { apiClient } from '../client';

const ProcessedFileListSchema = z.array(ProcessedFileSchema);

const FileListResponseSchema = z.object({
  data: ProcessedFileListSchema,
  pagination: z.object({
    page: z.number(),
    pageSize: z.number(),
    total: z.number(),
  }),
});

export const filesAPI = {
  upload: async (file: File) => {
    const formData = new FormData();
    formData.append('file', file);
    return apiClient.upload<UploadResponse>('/files/upload', formData, {
      schema: UploadResponseSchema,
    });
  },

  uploadMultiple: async (files: File[]) => {
    const formData = new FormData();
    files.forEach((file, index) => {
      formData.append(`files[${index}]`, file);
    });
    return apiClient.upload<UploadResponse[]>('/files/upload/multiple', formData, {
      schema: z.array(UploadResponseSchema),
    });
  },

  get: (fileId: string) =>
    apiClient.get<ProcessedFile>(`/files/${fileId}`, {
      schema: ProcessedFileSchema,
    }),

  list: (params?: {
    status?: FileProcessingStatus;
    type?: string;
    startDate?: string;
    endDate?: string;
    page?: number;
    pageSize?: number;
  }) =>
    apiClient.get<{
      data: ProcessedFile[];
      pagination: { page: number; pageSize: number; total: number };
    }>('/files', {
      params,
      schema: FileListResponseSchema,
    }),

  delete: (fileId: string) => apiClient.delete<{ success: boolean }>(`/files/${fileId}`),

  getStatus: (fileId: string) =>
    apiClient.get<{
      status: FileProcessingStatus;
      progress: number;
      message?: string;
      result?: unknown;
    }>(`/files/${fileId}/status`),

  download: (fileId: string) =>
    apiClient.get<Blob>(`/files/${fileId}/download`, {
      headers: { Accept: '*/*' },
    }),

  reprocess: (
    fileId: string,
    options?: { parser?: string; parameters?: Record<string, unknown> }
  ) =>
    apiClient.post<ProcessedFile>(`/files/${fileId}/reprocess`, options, {
      schema: ProcessedFileSchema,
    }),

  getParsedData: (fileId: string) => apiClient.get<unknown>(`/files/${fileId}/data`),

  validate: async (file: File) => {
    const validation = FileUploadSchema.safeParse({
      name: file.name,
      size: file.size,
      type: file.type,
      lastModified: file.lastModified,
    });

    if (!validation.success) {
      return { valid: false, errors: validation.error.errors };
    }

    const formData = new FormData();
    formData.append('file', file);
    return apiClient.post<{ valid: boolean; errors?: string[]; warnings?: string[] }>(
      '/files/validate',
      formData
    );
  },

  getTemplates: () =>
    apiClient.get<
      Array<{
        id: string;
        name: string;
        description: string;
        fileType: string;
        downloadUrl: string;
      }>
    >('/files/templates'),

  importData: (
    fileId: string,
    options: {
      targetType: 'bioprocess' | 'equipment' | 'measurements';
      mappings?: Record<string, string>;
      validate?: boolean;
    }
  ) =>
    apiClient.post<{
      success: boolean;
      imported: number;
      failed: number;
      errors?: Array<{ row: number; error: string }>;
    }>(`/files/${fileId}/import`, options),
};
