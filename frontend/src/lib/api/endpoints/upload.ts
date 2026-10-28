import {
  type UploadDestinationAccepted,
  UploadDestinationAcceptedSchema,
} from '@/lib/validation/upload-destination.schema';
import { type UploadLimits, UploadLimitsSchema } from '@/lib/validation/upload-limits.schema';
import {
  type FileKindInference,
  FileKindInferenceSchema,
  type FileUploadOutcome,
  FileUploadOutcomeSchema,
} from '@/lib/validation/file-upload.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

const FILE_KIND_SAMPLE_BYTES = 64 * 1024;

function commandHeaders(config: RequestConfig, headers: Record<string, string>) {
  return { ...(config.headers as Record<string, string> | undefined), ...headers };
}

export const uploadAPI = {
  limits: (config: RequestConfig = {}) =>
    apiClient.get<UploadLimits>('/upload/limits', { ...config, schema: UploadLimitsSchema }),

  // The server reads only the header; sending the whole file would cost a second full upload.
  inferFileKind: (file: Blob, config: RequestConfig = {}) => {
    const formData = new FormData();
    formData.append('file', file.slice(0, FILE_KIND_SAMPLE_BYTES), 'header.csv');
    return apiClient.upload<FileKindInference>('/upload/file-kind', formData, {
      ...config,
      schema: FileKindInferenceSchema,
    });
  },

  // The same multipart with the same key is an exact replay and answers the original
  // receipt; the caller owns the key and must mint a new one for any changed part.
  plain: (formData: FormData, key: string, config: RequestConfig = {}) =>
    apiClient.upload<FileUploadOutcome>('/upload', formData, {
      ...config,
      headers: commandHeaders(config, { 'Idempotency-Key': key }),
      schema: FileUploadOutcomeSchema,
    }),

  toDestination: (formData: FormData, key: string, etag: string, config: RequestConfig = {}) =>
    apiClient.upload<UploadDestinationAccepted>('/upload', formData, {
      ...config,
      headers: commandHeaders(config, { 'Idempotency-Key': key, 'If-Match': etag }),
      schema: UploadDestinationAcceptedSchema,
    }),
};
